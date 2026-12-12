"""Apply signed receipt corrections to quantities, without excluding a whole SKU."""
from collections import defaultdict


def apply_inbound_adjustments(batches, orders, asof):
    queues=defaultdict(list);applied=[];unmatched=[]
    def key(po,sku,wh,owner):return tuple(str(v) for v in (po,sku,wh,owner))
    for b in batches:
        b['grossQty']=b['qty'];b['inboundAdjustQty']=0;b['adjustmentEvents']=[]
        queues[key(b['purchaseDoc'],b['sku'],b['whId'],b['owner'])].append(b)
    seen=set()
    relevant={b['sku'] for b in batches}
    for o in sorted(orders,key=lambda o:(o['io_date'],str(o['io_id']))):
        if o['io_date']>asof:continue
        for n,i in enumerate(o['items']):
            if str(i['sku_id']) not in relevant:continue
            if float(i['qty'])>=0:continue
            identity=(str(o['io_id']),str(i.get('ioi_id') or n))
            if identity in seen:continue
            seen.add(identity);remaining=-float(i['qty'])
            qs=sorted([b for b in queues[key(o['po_id'],i['sku_id'],o['wh_id'],o['wms_co_id'])]
                if b['inbound']<=o['io_date']],key=lambda b:(b['inbound'],b['inboundDoc']),reverse=True)
            for b in qs:
                used=min(remaining,b['qty'])
                if used<=0:continue
                row={'adjustmentDoc':str(o['io_id']),'itemId':identity[1],'sku':b['sku'],
                    'inboundDoc':b['inboundDoc'],'inbound':b['inbound'],'qty':used,
                    'time':o['io_date'],'effectiveTime':o['io_date'],'method':'入库负数调整按同采购单商品仓库最近入库暂冲'}
                b['qty']-=used;b['inboundAdjustQty']+=used;b['adjustmentEvents'].append(row)
                applied.append(row);remaining-=used
                if remaining<=1e-7:break
            if remaining>1e-7:
                unmatched.append({'adjustmentDoc':str(o['io_id']),'sku':str(i['sku_id']),
                    'time':o['io_date'],'qty':remaining,'reason':'未找到同采购单商品仓库的本月可冲入库，保留提示，不排除商品'})
    return {'allocations':applied,'appliedQty':sum(r['qty'] for r in applied),'unmatched':unmatched}
