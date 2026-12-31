"""Refresh today's logs and month receipts/returns into a staging snapshot."""
import argparse,json,sys,shutil
from pathlib import Path
from datetime import datetime,timedelta
from sync_jst_processing import Client,fetch_inbound,INBOUND,parse_date,date_text,CHINA,save,SyncError
from sync_jst_worklogs import fetch_logs,ENROLMENT_TYPES,NODE_TYPES
from sync_jst_returns import fetch_returns

def merge_logs(old, fresh, day, end):
    """Replace the scanned interval and exclude records after the requested cutoff."""
    rows={str(r['autoid']):r for r in old if r['created']<date_text(day)}
    rows.update({str(r['autoid']):r for r in fresh})
    return sorted((r for r in rows.values() if r['created']<=date_text(end)),key=lambda r:(r['created'],str(r['autoid'])))

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8');live=Path('work/jst-live');read=lambda n:json.loads((live/n).read_text(encoding='utf8'))
    parser=argparse.ArgumentParser();parser.add_argument('config');parser.add_argument('--end');args=parser.parse_args()
    now=datetime.now(CHINA).replace(microsecond=0)
    end=parse_date(args.end) if args.end else now
    if end>now or end<parse_date('2026-12-01 00:00:00'):raise SyncError('数据截止时间不在有效跟踪范围内')
    # Resume from the oldest successful cutoff, including missed/Sunday days.
    old=read('enrolment.json');oldnodes=read('nodes.json')
    day=min(parse_date(old['query_end']),parse_date(oldnodes['query_end']),end).replace(hour=0,minute=0,second=0)
    start=parse_date('2026-12-01 00:00:00');dest=live/'refresh-staging';dest.mkdir(exist_ok=True)
    save(dest/'refresh-status.json',{'complete':False,'cutoff':date_text(end)})
    c=Client(args.config);c.cache_dir=dest/('pages-'+now.strftime('%Y%m%d-%H%M%S'))
    inbound=fetch_inbound(c,start,end,dest)
    today=fetch_logs(c,day,end,ENROLMENT_TYPES,[None],dest/'today-enrolment.json')
    en={**old,'query_end':date_text(end),'checked_at':date_text(datetime.now(CHINA)),
        'rows':merge_logs(old['rows'],today['rows'],day,end),'refreshMethod':'保留历史，补扫至指定截止；排除截止后的记录'}
    save(dest/'enrolment.json',en)
    skus=sorted({str(r['sku_id']) for r in en['rows']})
    previous={str(r['sku_id']) for r in old['rows'] if r['created']<=date_text(end)};newskus=sorted(set(skus)-previous)
    types=sorted(set(NODE_TYPES)|{'质检','PurchaseOut'})
    groups=[skus[i:i+1000] for i in range(0,len(skus),1000)]
    todaynodes=fetch_logs(c,day,end,types,groups,dest/'today-nodes.json')
    rows={str(r['autoid']):r for r in oldnodes['rows'] if r['created']<date_text(day)}
    history={'rows':[]}
    if newskus:
        history=fetch_logs(c,start,day-timedelta(seconds=1),types,[newskus[i:i+1000] for i in range(0,len(newskus),1000)],dest/'new-sku-history.json')
        rows.update({str(r['autoid']):r for r in history['rows'] if r['type'] in NODE_TYPES})
    evidence={str(r['autoid']):r for r in read('overdue-audit/raw.json')['rows']}
    if (live/'return-evidence.json').exists():
        evidence.update({str(r['autoid']):r for r in read('return-evidence.json')['rows'] if r['created']<date_text(day)})
    evidence.update({str(r['autoid']):r for r in history['rows']})
    evidence.update({str(r['autoid']):r for r in todaynodes['rows']})
    rows.update({str(r['autoid']):r for r in todaynodes['rows'] if r['type'] in NODE_TYPES})
    ns={**oldnodes,'query_end':date_text(end),'checked_at':date_text(datetime.now(CHINA)),
        'rows':sorted((r for r in rows.values() if r['created']<=date_text(end)),key=lambda x:x['created']),'sku_groups':groups,
        'refreshMethod':'保留历史，补扫至指定截止；新入选商品补历史；排除截止后的记录'}
    save(dest/'nodes.json',ns)
    save(dest/'return-evidence.json',{'complete':True,'query_end':date_text(end),'rows':[r for r in evidence.values() if r['created']<=date_text(end)]})
    ret=fetch_returns(c,start,end,dest)
    ids=sorted({int(o['po_id']) for o in ret['orders'] if o.get('po_id') and any(str(i['sku_id']) in set(skus) for i in o['items'])})
    origins={}
    for offset in range(0,len(ids),30):
        for page in range(1,501):
            d=c.call(INBOUND,{'po_ids':ids[offset:offset+30],'statuss':['Confirmed','Archive'],'page_size':50,'page_index':page})['data']
            for o in d['datas']:
                if parse_date(o['io_date'])<=end:origins[str(o['io_id'])]=o
            if not d['has_next']:break
        else:raise SyncError('退货原采购单历史分页未完成')
    for o in inbound['orders']:origins[str(o['io_id'])]=o
    save(dest/'return-origins.json',{'complete':True,'po_ids':ids,'orders':list(origins.values()),'fetched_at':date_text(datetime.now(CHINA))})
    backup=live/('snapshot-'+end.strftime('%Y%m%d-%H%M%S'));backup.mkdir(exist_ok=True)
    for name in ['inbound.json','enrolment.json','nodes.json','returns.json','return-origins.json','return-evidence.json']:
        if (live/name).exists():shutil.copy2(live/name,backup/name)
        shutil.copy2(dest/name,live/name)
    save(dest/'refresh-status.json',{'complete':True,'cutoff':date_text(end),'checkedAt':date_text(datetime.now(CHINA)),'newSkus':newskus,
        'inboundOrders':len(inbound['orders']),'enrolmentRows':len(en['rows']),'nodeRows':len(ns['rows']),'returnOrders':len(ret['orders'])})
    print(json.dumps(json.loads((dest/'refresh-status.json').read_text(encoding='utf8')),ensure_ascii=False),flush=True)
