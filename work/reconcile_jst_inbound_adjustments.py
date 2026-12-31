"""Deduct defective units from preceding receipts of the same SKU/warehouse/owner."""
from collections import defaultdict


def apply_inbound_adjustments(batches, orders, asof):
    queues=defaultdict(list);applied=[];unmatched=[]
    # A defect can be posted against an older purchase order. Its PO must not
    # force the deduction onto an already finished historical receipt.
    def key(sku,wh,owner):return tuple(str(v) for v in (sku,wh,owner))
    for b in batches:
        b['grossQty']=b['qty'];b['inboundAdjustQty']=0;b['adjustmentEvents']=[]
        queues[key(b['sku'],b['whId'],b['owner'])].append(b)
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
            qs=sorted([b for b in queues[key(i['sku_id'],o['wh_id'],o['wms_co_id'])]
                if b['inbound']<=o['io_date']],key=lambda b:(b['inbound'],b['inboundDoc']),reverse=True)
            for b in qs:
                used=min(remaining,b['qty'])
                if used<=0:continue
                row={'adjustmentDoc':str(o['io_id']),'itemId':identity[1],'sku':b['sku'],
                    'inboundDoc':b['inboundDoc'],'inbound':b['inbound'],'qty':used,
                    'time':o['io_date'],'effectiveTime':o['io_date'],
                    'adjustmentPurchaseDoc':str(o.get('po_id') or ''),'purchaseDoc':b['purchaseDoc'],
                    'method':'次品负数入库按同商品仓库货主、发生前最近入库冲减，不限制采购单（批次推算）'}
                b['qty']-=used;b['inboundAdjustQty']+=used;b['adjustmentEvents'].append(row)
                applied.append(row);remaining-=used
                if remaining<=1e-7:break
            if remaining>1e-7:
                unmatched.append({'adjustmentDoc':str(o['io_id']),'sku':str(i['sku_id']),
                    'time':o['io_date'],'qty':remaining,'reason':'未找到同商品仓库货主、发生前的可冲入库，保留提示，不冲未来批次、不排除商品'})
    return {'allocations':applied,'appliedQty':sum(r['qty'] for r in applied),'unmatched':unmatched}
