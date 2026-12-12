"""Read procurement return documents; official documentation: docType=8, docId=36."""
import argparse
from datetime import datetime, timedelta
from pathlib import Path
import json
import sys
from sync_jst_processing import Client, PURCHASEOUT, SyncError, parse_date, date_text, save, CHINA


def fetch_returns(client, start, end, output):
    orders={}; windows=[]; cursor=start
    while cursor<=end:
        stop=min(end,cursor+timedelta(days=7)-timedelta(seconds=1))
        window={'start':date_text(cursor),'end':date_text(stop),'pages':0,'complete':False}
        seen=set()
        for page in range(1,501):
            response=client.call(PURCHASEOUT,{'date_type':2,'modified_begin':date_text(cursor),
                'modified_end':date_text(stop),'page_index':page,'page_size':50})
            data=response.get('data')
            if not isinstance(data,dict) or not isinstance(data.get('datas'),list) or not isinstance(data.get('has_next'),bool):
                raise SyncError('采购退货分页结构异常')
            rows=data['datas']; signature=tuple(str(r['io_id']) for r in rows)
            if signature and signature in seen: raise SyncError('采购退货重复分页')
            seen.add(signature)
            for row in rows:
                if not cursor<=parse_date(row['io_date'])<=stop+timedelta(microseconds=999999):
                    raise SyncError('采购退货日期超出查询范围')
                # Retain reconciliation fields, omit supplier addresses/phones and monetary data.
                record={k:row.get(k) for k in ('io_id','po_id','created_po_id','io_date','modified',
                    'status','wms_co_id','wh_id','warehouse','remark','out_io_id','so_id')}
                record['items']=[{k:i.get(k) for k in ('ioi_id','sku_id','i_id','qty','properties_value','batch_no','remark','co_id')}
                    for i in (row.get('items') or [])]
                orders[str(row['io_id'])]=record
            window['pages']+=1
            print(json.dumps({'window':window['start'],'page':page,'received':len(rows),'orders':len(orders)}),flush=True)
            if not data['has_next']:window['complete']=True;break
        if not window['complete']:raise SyncError('采购退货分页未完成')
        windows.append(window);cursor=stop+timedelta(seconds=1)
    result={'source':'聚水潭采购退货API','endpoint':PURCHASEOUT,'complete':True,
        'query_start':date_text(start),'query_end':date_text(end),'fetched_at':date_text(datetime.now(CHINA)),
        'windows':windows,'orders':sorted(orders.values(),key=lambda o:(o['io_date'],str(o['io_id'])))}
    save(output/'returns.json',result)
    return result


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--output',default='work/jst-live');p.add_argument('--tracking-end',help='跟踪截止，可晚于入库月份，例如次月上架');a=p.parse_args()
    out=Path(a.output);inbound=json.loads((out/'inbound.json').read_text(encoding='utf8'))
    c=Client(a.config);c.cache_dir=out/'pages'
    end=parse_date(a.tracking_end or inbound['query_end'])
    if end<parse_date(inbound['query_end']):raise SyncError('跟踪截止早于入库截止')
    fetch_returns(c,parse_date(inbound['query_start']),end,out)
