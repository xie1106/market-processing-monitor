"""Conservative return attribution: purchase order + exact SKU + warehouse + owner.

Same purchase order's December receipts are provisionally FIFO, never claimed as an
explicit receipt join. Positive pre-month history or signed corrections block deduction.
"""
from collections import defaultdict
from datetime import timedelta
from sync_jst_processing import parse_date, date_text


def reconcile_returns(batches, returns, origins, start, end, worklogs=None, reviewed_groups=None):
    assert returns['complete'] and returns['query_start']==start and returns['query_end']==end
    assert origins and origins['complete']
    def key(po,sku,wh,owner):return tuple(str(v) for v in (po,sku,wh,owner))
    queues=defaultdict(list); historical=set(); signed=set(); rows=[]; allocations=[]; pending={}
    for b in batches:
        b.setdefault('grossQty',b['qty']);b['returnQty']=0;b['returnEvents']=[]
        queues[key(b['purchaseDoc'],b['sku'],b['whId'],b['owner'])].append(b)
    for o in origins['orders']:
        for i in o['items']:
            k=key(o['po_id'],i['sku_id'],o['wh_id'],o['wms_co_id'])
            if float(i['qty'])<0:signed.add(k)
            if o['io_date']<start and float(i['qty'])>0:historical.add(k)
    for o in returns['orders']:
        for i in o['items']:
            if o['status'] in ('Confirmed','Archive') and float(i['qty'])<0:
                signed.add(key(o['po_id'],i['sku_id'],o['wh_id'],o['wms_co_id']))
    relevant={b['sku'] for b in batches}; seen=set()
    def qc_receipt_evidence(order,sku,qty,k):
        # QC creates paired PurchaseOut and QC log entries in the same operation.
        # Require a single receipt, same operator/owner, exact return ID and quantity;
        # proximity to the order date alone is never enough to override ambiguity.
        if qty<=0 or not str(order.get('remark') or '').startswith('质检库存处理创建'):
            return None
        logs=worklogs or []
        outs=[e for e in logs if e['type']=='PurchaseOut' and str(e['sku_id'])==sku
            and str(e.get('id1'))==str(order['io_id']) and float(e['qty'])==qty
            and str(e.get('owner_co_id'))==str(order['wms_co_id'])
            and abs((parse_date(e['created'])-parse_date(order['io_date'])).total_seconds())<=2]
        matches={}
        for out in outs:
            for e in logs:
                if e['type']!='质检' or str(e['sku_id'])!=sku or float(e['qty'])<=0:continue
                if e.get('creator')!=out.get('creator') or e.get('creator') is None:continue
                if str(e.get('owner_co_id'))!=str(order['wms_co_id']):continue
                if abs((parse_date(e['created'])-parse_date(out['created'])).total_seconds())>0.1:continue
                for b in queues[k]:
                    if str(e.get('id1'))==b['inboundDoc'] and b['inbound']<=out['created']:
                        matches[b['inboundDoc']]={'batch':b,'returnLogId':str(out['autoid']),
                            'qcLogId':str(e['autoid']),'time':out['created']}
        return next(iter(matches.values())) if len(matches)==1 else None
    for o in sorted(returns['orders'],key=lambda r:(r['io_date'],str(r['io_id']))):
        for n,i in enumerate(o['items']):
            identity=(str(o['io_id']),str(i.get('ioi_id') or 'row'+str(n)))
            if identity in seen:continue
            seen.add(identity)
            sku=str(i['sku_id']);qty=float(i['qty']);k=key(o['po_id'],sku,o['wh_id'],o['wms_co_id'])
            if sku not in relevant:continue
            row={'returnDoc':str(o['io_id']),'itemId':identity[1],'purchaseDoc':str(o.get('po_id') or ''),
                'sku':sku,'style':str(i['i_id']),'spec':i.get('properties_value'),
                'time':o['io_date'],'qty':qty,'appliedQty':0,'status':o['status'],
                'warehouse':o['warehouse'],'whId':o['wh_id'],'remark':o.get('remark'),
                'eligible':sku in relevant,'allocations':[]}
            # Source timestamps have only seconds: place return after receipt milliseconds in that second.
            effective=(parse_date(o['io_date'])+timedelta(microseconds=999999)).strftime('%Y-%m-%d %H:%M:%S.%f')
            qs=sorted([b for b in queues[k] if b['inbound']<=effective],key=lambda b:(b['inbound'],b['inboundDoc']))
            evidence=qc_receipt_evidence(o,sku,qty,k)
            if evidence:
                qs=[evidence['batch']]
                effective=evidence['time']
                row['receiptEvidence']={name:evidence[name] for name in ('returnLogId','qcLogId','time')}
            reason=None
            if o['status'] not in ('Confirmed','Archive'):reason='单据未生效或已作废，不扣减'
            elif sku not in relevant:reason='未命中本次统计商品，不扣减'
            elif not o.get('po_id'):reason='缺少原采购单号，不能确认本月入库归属'
            elif k in signed and not evidence:reason='同采购单商品存在负数入库或退货冲销，待核对，未重复扣减'
            elif k in historical and not evidence:reason='同采购单商品存在月前入库，退货未指明原入库批次，待核对'
            elif qty<=0:reason='非正数退货，待核对'
            elif not qs:reason='没有匹配的本月已入库批次，未扣减'
            elif qty>sum(b['qty'] for b in qs)+1e-7:reason='退货超过同采购单商品当时本月可扣数量，整笔待核对'
            if reason:
                row['reason']=reason;row['matchStatus']='待核对' if sku in relevant and o['status'] in ('Confirmed','Archive') else '范围外或未生效'
                # Keep the cohort in the report; unresolved attribution is a warning only.
                if row['matchStatus']=='待核对':
                    affected=qs if o.get('po_id') else [b for b in batches if b['sku']==sku and b['inbound']<=effective and str(b['whId'])==str(o['wh_id'])]
                    for b in affected:pending[b['sku']]='采购退货归属或冲销待核对；未确认数量尚未扣减，商品继续统计'
            else:
                remaining=qty
                for b in qs:
                    used=min(b['qty'],remaining)
                    if used<=0:continue
                    a={'returnDoc':row['returnDoc'],'itemId':row['itemId'],'sku':sku,
                        'inboundDoc':b['inboundDoc'],'inbound':b['inbound'],'purchaseDoc':b['purchaseDoc'],
                        'time':o['io_date'],'effectiveTime':effective,'qty':used,
                        'method':'同次质检退货日志核对入库批次' if evidence else '采购单+商品+仓库匹配，入库批次FIFO推算'}
                    b['qty']-=used;b['returnQty']+=used;b['returnEvents'].append(a)
                    allocations.append(a);row['allocations'].append(a);remaining-=used
                    if remaining<=1e-7:break
                row['appliedQty']=qty;row['matchStatus']='FIFO暂扣';row['reason']='原采购单商品及仓库一致；未返回原入库单号，按本月入库先后推算'
                if evidence:
                    row['reason']='同次采购退货与质检日志的商品、货主及操作人一致，质检明确引用此入库单；入库调整另按已匹配数量扣减'
            rows.append(row)
    # Signed return documents need a reviewed, quantity-conserving group. Never
    # silently treat every negative document as an independent new receipt.
    for group in reviewed_groups or []:
        if not start<=group['effectiveTime'][:19]<=end:continue
        selected=[r for r in rows if r['sku']==group['sku'] and r['returnDoc'] in group['documents']]
        if len(selected)!=len(group['documents']):raise ValueError('Reviewed return group documents missing or duplicated')
        if any(r['qty']!=group['documents'][r['returnDoc']] or r['appliedQty'] or r['status'] not in ('Confirmed','Archive')
            or r['purchaseDoc']!=group['purchaseDoc'] or str(r['whId'])!=str(group['whId']) for r in selected):
            raise ValueError('Reviewed return group documents changed')
        net=sum(r['qty'] for r in selected)
        if net<=0 or abs(net-group['qty'])>1e-7:raise ValueError('Reviewed return group net quantity mismatch')
        for row in selected:
            matches=[e for e in worklogs or [] if e['type']=='PurchaseOut' and str(e['id1'])==row['returnDoc']
                and str(e['sku_id'])==group['sku'] and float(e['qty'])==row['qty']
                and str(e.get('owner_co_id'))==str(group['owner']) and e.get('creator')==group['creator']
                and abs((parse_date(e['created'])-parse_date(row['time'])).total_seconds())<=2]
            if len(matches)!=1:raise ValueError('Reviewed return group lacks unique matching operation log')
        candidates=[b for b in batches if b['sku']==group['sku'] and b['inboundDoc']==group['inboundDoc']
            and b['purchaseDoc']==group['purchaseDoc'] and str(b['whId'])==str(group['whId'])
            and str(b['owner'])==str(group['owner']) and b['inbound']<=group['effectiveTime'] and b['qty']>=net]
        if len(candidates)!=1:raise ValueError('Reviewed return group batch changed')
        b=candidates[0];positive=next(r for r in selected if r['returnDoc']==group['netReturnDoc'])
        a={'returnDoc':positive['returnDoc'],'itemId':positive['itemId'],'sku':b['sku'],
            'inboundDoc':b['inboundDoc'],'inbound':b['inbound'],'purchaseDoc':b['purchaseDoc'],
            'time':positive['time'],'effectiveTime':group['effectiveTime'],'qty':net,
            'method':'已核对冲销组净额，原入库批次按FIFO推算','reviewedGroup':group['id'],'evidence':group['evidence']}
        b['qty']-=net;b['returnQty']+=net;b['returnEvents'].append(a);allocations.append(a)
        for row in selected:
            row.update(matchStatus='冲销组已核对',reason=group['evidence'],reviewedGroup=group['id'])
        positive['appliedQty']=net;positive['allocations'].append(a)
    pending={r['sku']:'采购退货归属或冲销待核对；未确认数量尚未扣减，商品继续统计'
        for r in rows if r['matchStatus']=='待核对'}
    return {'complete':True,'fetchedAt':returns['fetched_at'],'orders':len(returns['orders']),
        'scopeOrders':len({r['returnDoc'] for r in rows}),
        'rows':rows,'allocations':allocations,'appliedQty':sum(r['appliedQty'] for r in rows),
        'pendingPositiveQty':sum(max(0,r['qty']) for r in rows if r['matchStatus']=='待核对'),
        'pendingRows':sum(r['matchStatus']=='待核对' for r in rows),
        'rule':'仅扣已生效正数退货；采购单+商品+仓库+货主匹配，历史入库/冲销/超额待核对；原入库批次为FIFO推算',
        'pendingSkuReasons':pending}
