"""Resumable read-only work-log scan using the official WMS log API."""
import argparse
from datetime import timedelta, datetime
import json
from pathlib import Path
import sys

from sync_jst_processing import Client, SyncError, WORKLOG, CHINA, parse_date, date_text, save

ENROLMENT_TYPES = ['CustomerType_17', '质检']
# Custom codes are verified against actual operation remarks, not inferred by number.
NODE_TYPES = sorted({'In', 'PurchaseIn', 'PurchaseInCount', '直接采购入库',
    'CustomerType_3', 'CustomerType_13', 'Shelve', 'InShelve', 'PackShelve',
    'InoutSkuShelve', '一键上架', 'InitShelve', 'Pack', '入库装箱'})


def fetch_logs(client, start, end, types, sku_groups, destination):
    rows = {}
    windows = []
    state = {'endpoint': WORKLOG, 'query_start': date_text(start), 'query_end': date_text(end),
             'types': types, 'sku_groups': sku_groups, 'complete': False, 'windows': windows}

    def checkpoint(error=None):
        state.update(checked_at=date_text(datetime.now(CHINA)), rows=list(rows.values()))
        if error:
            state['error'] = str(error)
            state['api_error'] = client.last_error
        save(destination.with_name(destination.stem+'-partial.json'), state)

    try:
        for group_index, skus in enumerate(sku_groups):
            cursor = start
            while cursor <= end:
                window_end = min(end, cursor+timedelta(days=1)-timedelta(seconds=1))
                window = {'group': group_index, 'start': date_text(cursor),
                          'end': date_text(window_end), 'pages': 0, 'complete': False}
                windows.append(window)
                seen_pages = set()
                for page in range(5001):
                    biz = {'created_date_start': date_text(cursor), 'created_date_end': date_text(window_end),
                           'types': types, 'page_num': page, 'page_size': 50}
                    if skus is not None:
                        biz['sku_ids'] = skus
                    result = client.call(WORKLOG, biz)
                    data = result.get('data')
                    if not isinstance(data, list) or len(data)>50:
                        raise SyncError('工作日志分页结构异常')
                    signature = tuple(str(r.get('autoid')) for r in data)
                    if signature and signature in seen_pages:
                        raise SyncError('工作日志重复分页，不能确认完整性')
                    seen_pages.add(signature)
                    added = 0
                    for row in data:
                        if row.get('autoid') is None:
                            raise SyncError('工作日志缺少唯一日志ID')
                        if types and row.get('type') not in types:
                            raise SyncError('接口返回了未查询的操作类型')
                        if skus is not None and str(row.get('sku_id')) not in skus:
                            raise SyncError('接口返回了未查询的商品')
                        when = parse_date(row['created'])
                        if not cursor<=when<=window_end+timedelta(microseconds=999999):
                            raise SyncError('接口返回了时间范围以外的工作日志')
                        key = str(row['autoid'])
                        if key not in rows:
                            rows[key] = row
                            added += 1
                        elif rows[key] != row:
                            raise SyncError('同一日志ID出现不同内容，需要核对')
                    if data and not added:
                        raise SyncError('工作日志本页无新增记录，不能确认分页完整性')
                    window['pages'] += 1
                    # API has no has_next: an explicit short terminal page is required.
                    if len(data)<50:
                        window['complete'] = True
                    checkpoint()
                    print(json.dumps({'group':group_index+1,'groups':len(sku_groups),
                        'window':date_text(cursor)[:10],'page':page,'received':len(data),
                        'logs_so_far':len(rows),'window_complete':window['complete']},
                        ensure_ascii=False),flush=True)
                    if window['complete']:
                        break
                if not window['complete']:
                    raise SyncError('工作日志分页达到上限，未完成扫描')
                cursor = window_end+timedelta(seconds=1)
    except SyncError as error:
        checkpoint(error)
        raise
    state.update(complete=True,checked_at=date_text(datetime.now(CHINA)),
                 rows=sorted(rows.values(),key=lambda r:(r['created'],str(r['autoid']))))
    save(destination,state)
    return state


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True)
    parser.add_argument('--stage',choices=['enrolment','nodes'],required=True)
    parser.add_argument('--start',default='2026-12-01 00:00:00')
    parser.add_argument('--end',required=True)
    parser.add_argument('--output',default='work/jst-live')
    parser.add_argument('--sku-chunk-size',type=int,default=1000)
    parser.add_argument('--cohort-tracking',action='store_true',help='保留入库月份及已筛商品，允许节点日志延续到次月')
    args=parser.parse_args()
    output=Path(args.output)
    client=Client(args.config)
    client.cache_dir=output/'pages'
    start,end=parse_date(args.start),parse_date(args.end)
    if start>end:
        raise SyncError('开始时间晚于结束时间')
    if args.stage=='enrolment':
        types,groups=ENROLMENT_TYPES,[None]
    else:
        enrolment=json.loads((output/'enrolment.json').read_text(encoding='utf-8'))
        if not enrolment.get('complete') or enrolment['query_start']!=args.start or (
            enrolment['query_end']!=args.end and not (args.cohort_tracking and enrolment['query_end']<=args.end)):
            raise SyncError('两个筛选动作尚未按相同范围完成抓取')
        skus=sorted({str(r['sku_id']) for r in enrolment['rows']})
        if not 1<=args.sku_chunk_size<=1000:
            raise SyncError('商品分组大小需为1至1000')
        groups=[skus[i:i+args.sku_chunk_size] for i in range(0,len(skus),args.sku_chunk_size)]
        types=NODE_TYPES
    result=fetch_logs(client,start,end,types,groups,output/(args.stage+'.json'))
    print(json.dumps({'stage':args.stage,'complete':result['complete'],
                      'logs':len(result['rows']),'windows':len(result['windows'])},ensure_ascii=False),flush=True)


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    try:
        main()
    except (SyncError,ValueError,OSError,KeyError) as error:
        print('日志抓取未完成：'+str(error),file=sys.stderr)
        sys.exit(1)
