"""Provisional SKU FIFO allocation. Opening WIP is unknown and explicitly uncalibrated."""
from collections import defaultdict, Counter
from datetime import datetime
import json
import re
from pathlib import Path
import sys
from sync_jst_processing import save, date_text, CHINA
from reconcile_jst_processing import hours, aggregate, SHELVES, OP_NAMES
from refresh_jst_partial import export_csv
from reconcile_jst_returns import reconcile_returns
from reconcile_jst_inbound_adjustments import apply_inbound_adjustments

ROOT=Path(__file__).resolve().parent
LIVE=ROOT/'jst-live'
OUT=ROOT.parent/'outputs'/'2026-12-12-processing-sla'


def non_market_style(style,scope):
    style=str(style)
    if style in scope.get('nonMarketStyles',{}):return True
    if any(style.startswith(prefix) for prefix in scope.get('candidatePrefixExceptions',[])):return False
    return any(re.fullmatch(pattern,style) for pattern in scope.get('ownGoodsStylePatterns',[]))


def allocate_fifo(batches,events,stage,excluded):
    """Allocate only to already received quantities; never carry excess into future receipts."""
    queues=defaultdict(list)
    for batch in sorted(batches,key=lambda b:(b['inbound'],b['inboundDoc'])):
        queues[batch['sku']].append(batch)
    allocation=[]
    unmatched=[]
    # A signed receipt correction restates the original received quantity. Unlike a
    # later physical procurement return, it must not consume an earlier shelf log.
    capacities={id(b):b.get('grossQty',b['qty'])-b.get('inboundAdjustQty',0) for b in batches}
    removed=[];corrections=[]
    stream=[(e['created'],0,str(e['autoid']),e,None) for e in events]
    for b in batches:
        for r in b.get('returnEvents',[]):
            stream.append((r['effectiveTime'],1,r['returnDoc'],r,b))
    for _,kind,_,event,returned_batch in sorted(stream,key=lambda x:(x[0],x[1],x[2])):
        if kind in (1,2):
            b=returned_batch;capacities[id(b)]-=event['qty']
            excess=max(0,sum(a['qty'] for a in b['allocations'][stage])-capacities[id(b)])
            # Without a unique unit link, remove unprocessed quantity first, then most recent processed units.
            for a in reversed(b['allocations'][stage]):
                cut=min(a['qty'],excess)
                if cut:
                    removed.append({**a,'qty':cut,'returnDoc':event.get('returnDoc'),
                        'adjustmentDoc':event.get('adjustmentDoc'),
                        'reason':'退货或入库调整先扣未加工余量，再按最近完成数量回退（推算）'})
                    a['qty']-=cut;excess-=cut
                if excess<=1e-7:break
            b['allocations'][stage][:]=[a for a in b['allocations'][stage] if a['qty']>1e-7]
            continue
        sku=str(event['sku_id']);qty=float(event['qty'])
        if qty<0:
            undo=-qty
            # Reverse only the actual amount: newest preceding positive operations first.
            # Unmatched positive quantities are cancelled before touching assigned quantities.
            candidates=[(r,False) for r in unmatched if r['sku']==sku and r['qty']>0]
            candidates += [(r,True) for b in queues[sku] for r in b['allocations'][stage] if r['qty']>0]
            candidates.sort(key=lambda pair:(pair[0]['time'],pair[0]['eventId']),reverse=True)
            for row,assigned in candidates:
                cut=min(undo,row['qty'])
                if cut<=0:continue
                corrections.append({**row,'qty':cut,'correctionId':str(event['autoid']),
                    'correctionTime':event['created'],'wasAssigned':assigned,'reason':'负数操作仅回退同商品最近已记录数量，不整商品排除'})
                row['qty']-=cut;undo-=cut
                if undo<=1e-7:break
            if undo>1e-7:
                corrections.append({'sku':sku,'qty':undo,'correctionId':str(event['autoid']),
                    'correctionTime':event['created'],'reason':'负数操作超出可回退历史数量，仅保留提示','unmatchedNegative':True})
            continue
        if qty==0:
            continue
        remaining=qty
        reason=excluded.get(sku)
        if not reason:
            for batch in queues[sku]:
                if batch['inbound']>event['created']:
                    break
                capacity=capacities[id(batch)]-sum(a['qty'] for a in batch['allocations'][stage])
                used=min(capacity,remaining)
                if used<=0:
                    continue
                item={'eventId':str(event['autoid']),'sku':sku,'stage':stage,
                      'inboundDoc':batch['inboundDoc'],'inbound':batch['inbound'],
                      'time':event['created'],'qty':used,'hours':hours(batch['inbound'],event['created']),
                      'method':'FIFO推算','operationType':event['type']}
                batch['allocations'][stage].append(item)
                allocation.append(item)
                remaining-=used
                if remaining<=1e-9:
                    break
        if remaining>1e-9:
            unmatched.append({'eventId':str(event['autoid']),'sku':sku,'stage':stage,
                'time':event['created'],'qty':remaining,'operationType':event['type'],
                'reason':reason or '当时已入库批次的剩余数量不足，可能为期初库存、返工或其他来源；不转配未来入库'})
    for b in batches:b['allocations'][stage][:]=[a for a in b['allocations'][stage] if a['qty']>1e-7]
    unmatched=[r for r in unmatched if r['qty']>1e-7]
    allocation=[a for b in batches for a in b['allocations'][stage]]
    for event in events:
        if float(event['qty'])<=0:continue
        identity=str(event['autoid'])
        assert abs(sum(a['qty'] for a in allocation if a['eventId']==identity)+
            sum(a['qty'] for a in unmatched if a['eventId']==identity)+
            sum(a['qty'] for a in removed if a['eventId']==identity)+
            sum(a['qty'] for a in corrections if a.get('eventId')==identity)-float(event['qty']))<1e-7
    for b in batches:b.setdefault('returnedProcessed',{})[stage]=[a for a in removed if a['inboundDoc']==b['inboundDoc'] and a['sku']==b['sku']]
    for b in batches:b.setdefault('operationCorrections',{})[stage]=[a for a in corrections if a.get('inboundDoc')==b['inboundDoc'] and a['sku']==b['sku']]
    return allocation,unmatched


def build_fifo(inbound,enrolment,nodes,explicit,prior=None,returns=None,origins=None,return_logs=None,market_scope=None,reviewed_return_groups=None):
    assert inbound['inbound_pages_complete'] and enrolment['complete'] and nodes['complete']
    assert nodes['query_start']==inbound['query_start'] and enrolment['query_start']==inbound['query_start']
    asof=nodes['query_end']
    assert asof>=inbound['query_end'] and asof>=enrolment['query_end']
    market_scope=market_scope or {}
    nonmarket={str(i['i_id']) for o in inbound['orders'] for i in o['items'] if non_market_style(i['i_id'],market_scope)}
    nonmarket.update(market_scope.get('nonMarketStyles',{}))
    nonmarket_skus={str(i['sku_id']) for o in inbound['orders'] for i in o['items'] if str(i['i_id']) in nonmarket}
    routes=defaultdict(set)
    qualifying=defaultdict(list)
    for event in enrolment['rows']:
        # Eligibility is per exact SKU over the tracking interval, not per receipt day.
        # A later QC log must still enrol that SKU's earlier receipt batches.
        if event['type'] not in ('质检','CustomerType_17'):
            continue
        if str(event['sku_id']) in nonmarket_skus:
            continue
        if not enrolment['query_start']<=event['created'][:19]<=enrolment['query_end']:
            continue
        if event['type']=='CustomerType_17' and not str(event.get('remark') or '').startswith(OP_NAMES['CustomerType_17']):
            raise ValueError('挂吊牌自定义操作代码与已验证名称不一致')
        routes[str(event['sku_id'])].add('需质检' if event['type']=='质检' else '免质检')
        qualifying[str(event['sku_id'])].append(event)
    ware=defaultdict(set);bad_receipt=set();receipts={}
    for order in inbound['orders']:
        if not inbound['query_start']<=order['io_date'][:19]<=inbound['query_end']:
            continue
        for item in order['items']:
            sku=str(item['sku_id'])
            if sku not in routes or str(item['i_id']) in nonmarket:
                continue
            ware[sku].add(str(order['wh_id']))
            if float(item['qty'])<=0:
                bad_receipt.add(sku)
                continue
            key=(str(order['io_id']),sku)
            if key not in receipts:
                receipts[key]={'id':key[0]+'|'+sku,'inboundDoc':key[0],'purchaseDoc':str(order['po_id']),
                    'sku':sku,'style':str(item['i_id']),'spec':item.get('properties_value'),
                    'inbound':order['io_date'],'warehouse':order.get('warehouse'),'whId':order['wh_id'],'owner':order['wms_co_id'],'qty':0,
                    'route':next(iter(routes[sku])) if len(routes[sku])==1 else '流程待分批',
                    'qualifyingActions':sorted({OP_NAMES[e['type']] for e in qualifying[sku]}),
                    'firstQualifyingAt':min(e['created'] for e in qualifying[sku]),
                    'marketStatus':'已确认市场货' if str(item['i_id']) in market_scope.get('marketStyles',{}) or sku in market_scope.get('marketSkus',{}) else '市场货身份待确认',
                    'allocations':{'car':[],'shelf':[]},'issues':[]}
            receipts[key]['qty']+=float(item['qty'])
    batches=list(receipts.values())
    adjustments=apply_inbound_adjustments(batches,inbound['orders'],asof)
    return_report=reconcile_returns(batches,returns,origins,inbound['query_start'],asof,return_logs,reviewed_return_groups) if returns else None
    for b in batches:
        b.setdefault('grossQty',b['qty']);b.setdefault('returnQty',0);b.setdefault('returnEvents',[])
    warnings=defaultdict(list)
    for sku in bad_receipt:warnings[sku].append('含零数或负数入库；只冲减可匹配数量，其余保留提示，商品继续统计')
    for sku,wh in ware.items():
        if len(wh)>1:warnings[sku].append('同商品有多个入库仓，按商品跨仓FIFO推算，不整商品排除')
    if return_report:
        for sku,reason in return_report['pendingSkuReasons'].items():warnings[sku].append(reason)
    car_events=[e for e in nodes['rows'] if e['type'] in ('CustomerType_3','CustomerType_13') and str(e['sku_id']) in routes]
    shelf_events=[e for e in nodes['rows'] if e['type'] in SHELVES and str(e['sku_id']) in routes]
    car_excluded={};shelf_excluded={}
    for e in car_events+shelf_events:
        if float(e['qty'])<0:warnings[str(e['sku_id'])].append('节点含负数操作，按实际数量回退最近记录，商品继续统计')
    car_alloc,car_unmatched=allocate_fifo(batches,car_events,'car',car_excluded)
    shelf_alloc,shelf_unmatched=allocate_fifo(batches,shelf_events,'shelf',shelf_excluded)
    explicit_batches={(b['inboundDoc'],b['sku']):b for b in explicit['batches']}
    historical_qc=defaultdict(float)
    if prior:
        old={str(o['io_id']) for o in prior['orders'] if o['io_date']<inbound['query_start']}
        for event in enrolment['rows']:
            if event['type']=='质检' and str(event.get('id1')) in old and event['qty']>0:
                historical_qc[str(event['sku_id'])]+=event['qty']
    for batch in batches:
        sku=batch['sku'];actual=explicit_batches.get((batch['inboundDoc'],sku))
        batch['issues'].extend(sorted(set(warnings[sku])))
        qc=actual['stages']['qc'] if actual else {'label':'入库至质检','qty':0,'hoursQty':0,'avg':None,'finishedAt':None,'valid':False}
        batch['stages']={'qc':dict(qc)}
        batch['actualQcEvents']=actual['events']['qc'] if actual else []
        # Keep raw QC evidence; net-cohort weighted duration uses earliest completed units up to net quantity.
        qrows=[];qremaining=batch['qty']
        if qc.get('valid'):
            for e in sorted(batch['actualQcEvents'],key=lambda e:e['time']):
                used=min(max(0,float(e['qty'])),qremaining)
                if used>0:qrows.append((used,hours(batch['inbound'],e['time']),e['time']));qremaining-=used
            qcount=sum(r[0] for r in qrows);weighted=sum(r[0]*r[1] for r in qrows)
            batch['stages']['qc'].update(qty=qcount,hoursQty=weighted,avg=weighted/qcount if qcount else None,
                finishedAt=max((r[2] for r in qrows),default=None) if qcount and abs(qcount-batch['qty'])<1e-7 else None)
        if batch['returnQty']:
            batch['issues'].append('采购退货暂扣 '+str(batch['returnQty'])+' 件；原采购单商品仓库匹配，入库批次FIFO推算；先扣未完成余量，必要时回退最近完成数量')
        for name,label in (('car','入库至车标'),('shelf','入库至上架')):
            rows=batch['allocations'][name];qty=sum(a['qty'] for a in rows)
            weighted=sum(a['hours']*a['qty'] for a in rows)
            excluded=car_excluded if name=='car' else shelf_excluded
            batch['stages'][name]={'label':label,'qty':qty,'hoursQty':weighted,'avg':weighted/qty if qty else None,
                'finishedAt':max(a['time'] for a in rows) if rows and abs(qty-batch['qty'])<1e-7 else None,
                'valid':sku not in excluded,'method':'FIFO推算'}
            if sku in excluded:
                batch['issues'].append(excluded[sku])
        if sku in historical_qc:
            batch['issues'].append('本月质检日志另引用历史入库 '+str(historical_qc[sku])+' 件；期初未完工余额待校准，未将历史整单重复计入本月队列')
        car_first=min((r['time'] for r in batch['allocations']['car']),default=None)
        shelf_first=min((r['time'] for r in batch['allocations']['shelf']),default=None)
        if car_first and shelf_first and shelf_first<car_first:
            batch['issues'].append('上架推算早于车标推算，两节点独立分配，流程顺序待核对')
        assessed=sku not in shelf_excluded
        elapsed=hours(batch['inbound'],asof);due=elapsed>36
        shelves=batch['allocations']['shelf'];done=sum(r['qty'] for r in shelves)
        good=sum(r['qty'] for r in shelves if r['hours']<=36)
        batch['metrics']={'qty':batch['qty'],'unknownQty':0 if assessed else batch['qty'],
            'assessedQty':batch['qty'] if assessed else 0,'good':good if assessed else 0,
            'due':batch['qty'] if assessed and due else 0,'lateDone':done-good if assessed else 0,
            'lateOpen':batch['qty']-done if assessed and due else 0,
            'observing':batch['qty']-done if assessed and not due else 0,
            'evaluatedQty':done+(batch['qty']-done if due else 0) if assessed else 0}
        batch['metrics'].update(grossQty=batch['grossQty'],returnQty=batch['returnQty'],inboundAdjustQty=batch['inboundAdjustQty'])
        batch['metrics'].update(doneQty=done,openQty=batch['qty']-done,
            allGood=good,elapsedHours=elapsed,warningQty=batch['qty'] if batch['issues'] else 0)
        batch['assessmentStatus']='FIFO暂算 · 期初待校准' if assessed else '异常待核对'
        batch['openingBalanceCalibrated']=False
        assert done<=batch['qty']+1e-7
    ordered=sorted(batches,key=lambda b:(b['inbound'],b['inboundDoc'],b['sku']))
    def metrics(bs):
        summary=aggregate(bs)
        summary.update(grossQty=sum(b['grossQty'] for b in bs),returnQty=sum(b['returnQty'] for b in bs))
        summary.update({key:sum(b['metrics'][key] for b in bs) for key in ('inboundAdjustQty','doneQty','openQty','allGood','warningQty','evaluatedQty')})
        summary['estimatedRate']=summary['good']/summary['qty'] if summary['qty'] else None
        assert abs(summary['evaluatedQty']-summary['good']-summary['lateDone']-summary['lateOpen'])<1e-7
        assert abs(summary['qty']-summary['evaluatedQty']-summary['observing']-summary['unknownQty'])<1e-7
        summary['rate']=None # No official rate while opening WIP is unknown.
        return summary
    daily=[{'day':day,**metrics([b for b in ordered if b['inbound'].startswith(day)])}
           for day in sorted({b['inbound'][:10] for b in ordered})]
    alerts=[]
    for batch in ordered:
        m=batch['metrics']
        if m['lateOpen'] or m['lateDone']:
            alerts.append({'inboundDoc':batch['inboundDoc'],'sku':batch['sku'],'style':batch['style'],
                'inbound':batch['inbound'],'lateOpen':m['lateOpen'],'lateDone':m['lateDone'],
                'elapsedHours':hours(batch['inbound'],asof),'method':'FIFO推算，期初未完工余额待校准',
                'confidence':'待人工核对','sendAllowed':False})
    return {'source':'聚水潭API · FIFO推算版','method':'FIFO推算','queryStart':inbound['query_start'],
        'asOf':asof,'builtAt':date_text(datetime.now(CHINA)),'apiScanComplete':True,
        'openingBalanceCalibrated':False,'openingAssumption':'本月入库队列暂不加入未知期初余额；不能解释为期初库存为零',
        'allocationRule':'同商品按入库先后FIFO分摊；跨仓、冲销及退货待核对仅提示，不整商品排除；节点负数只回退对应数量；车标与上架独立分配',
        'scopeRule':'考核对象仅市场货且有质检或外采挂吊牌（不用质检）任一动作；当前仅完成明确非市场货排除，其余市场货身份待核准；动作允许晚于入库，按原入库月份建立批次，净入库扣除入库调整和已匹配采购退货；同商品先入库先上架，跨日跨月完成仍归原入库月，36小时从每批实际入库时间连续计算',
        'marketScope':{**market_scope,'excludedStyles':sorted(nonmarket),
            'status':'市场货范围待核准' if not market_scope.get('classificationComplete') else '市场货范围已核准',
            'excludedSkuCount':len(nonmarket_skus)},
        'rateRule':'36小时内上架件数 / 净入库总件数；未超36小时且未上架的数量列为观察中，仍计入分母，尚不判为超时',
        'cohortEnd':inbound['query_end'],'trackingEnd':asof,'crossMonthTracking':True,'inboundAdjustments':adjustments,
        'inboundOrders':len(inbound['orders']),'eligibleSkuCount':len(routes),
        'enrolmentRows':len(enrolment['rows']),'nodeRows':len(nodes['rows']),
        'summary':metrics(ordered),'daily':daily,'batches':ordered,
        'allocations':car_alloc+shelf_alloc,'unmatched':car_unmatched+shelf_unmatched,
        'unmatchedCounts':dict(Counter(r['stage'] for r in car_unmatched+shelf_unmatched)),
        'historicalQcSkuCount':len(historical_qc),'historicalQcQty':sum(historical_qc.values()),
        'returns':return_report,'alerts':alerts,'officialRate':None,'dingtalkSent':False}


def main():
    def load(name):return json.loads((LIVE/name).read_text(encoding='utf-8'))
    prior=load('prior-receipts.json') if (LIVE/'prior-receipts.json').exists() else None
    returns=load('returns.json') if (LIVE/'returns.json').exists() else None
    origins=load('return-origins.json') if returns else None
    inbound=load('inbound.json');enrolment=load('enrolment.json');nodes=load('nodes.json')
    explicit=load('processing-report.json')
    if nodes['query_end']>inbound['query_end'] or explicit['asOf']!=nodes['query_end']:
        from reconcile_jst_processing import build_report
        # Preserve receipt cohort; strict QC joins can use later logs without adding January receipts.
        if enrolment['query_end']!=nodes['query_end']:
            raise ValueError('跨月跟踪请先将指定动作日志同步到与节点相同的截止时间')
        explicit=build_report({**inbound,'query_end':nodes['query_end']},enrolment,nodes)
    return_logs=None
    if (LIVE/'return-evidence.json').exists():
        evidence=load('return-evidence.json')
        if evidence['complete'] and evidence['query_end']==nodes['query_end']:return_logs=evidence['rows']
    elif (LIVE/'overdue-audit/raw.json').exists():
        evidence=load('overdue-audit/raw.json')
        if evidence['complete'] and evidence['query_end']==nodes['query_end']:
            return_logs=evidence['rows']
    market_scope=json.loads((ROOT/'market_goods_scope.json').read_text(encoding='utf8'))
    reviewed_path=ROOT/'reviewed_return_groups.json'
    reviewed=json.loads(reviewed_path.read_text(encoding='utf8'))['groups'] if reviewed_path.exists() else []
    report=build_fifo(inbound,enrolment,nodes,explicit,prior,returns,origins,return_logs,market_scope,reviewed)
    save(LIVE/'fifo-report.json',report)
    save(OUT/'FIFO推算_批次与分摊.json',report)
    save(OUT/'入库冲减_数量明细.json',report['inboundAdjustments'])
    if report['returns']:
        save(OUT/'采购退货_匹配与扣减.json',report['returns'])
        export_csv('采购退货_全部明细.csv',['退货单','退货明细ID','采购单','款式','商品编码','规格','退货时间','退货仓库','单据状态','原退货数量','本月暂扣数量','匹配状态','原因'],[[r[k] for k in ('returnDoc','itemId','purchaseDoc','style','sku','spec','time','warehouse','status','qty','appliedQty','matchStatus','reason')] for r in report['returns']['rows']])
        export_csv('采购退货_批次扣减.csv',['退货单','退货明细ID','采购单','商品编码','退货时间','暂配入库单','入库时间','扣减数量','关联依据'],[[r[k] for k in ('returnDoc','itemId','purchaseDoc','sku','time','inboundDoc','inbound','qty','method')] for r in report['returns']['allocations']])
    save(OUT/'FIFO推算_催办预览.json',{'estimated':True,'openingBalanceCalibrated':False,
        'sendAllowed':False,'asOf':report['asOf'],'alerts':report['alerts']})
    export_csv('FIFO推算_每日时效.csv',['入库日期','原入库件数','入库冲减','采购退货暂扣','净入库件数','净入库总件数（分母）','36H达标暂算件数','36H暂算达标率','推算超时未上架','推算超时已上架','未满36H','已上架','待上架','入库至质检小时','质检覆盖件数','入库至车标推算小时','车标覆盖件数','入库至上架推算小时','上架覆盖件数','口径'],[[r['day'],r['grossQty'],r['inboundAdjustQty'],r['returnQty'],r['qty'],r['qty'],r['good'],r['estimatedRate'],r['lateOpen'],r['lateDone'],r['observing'],r['doneQty'],r['openQty'],r['stages'].get('qc',{}).get('avg'),r['stages'].get('qc',{}).get('qty'),r['stages'].get('car',{}).get('avg'),r['stages'].get('car',{}).get('qty'),r['stages'].get('shelf',{}).get('avg'),r['stages'].get('shelf',{}).get('qty'),'FIFO暂算，跨月完成归原入库月，数据提示不整商品排除'] for r in report['daily']])
    export_csv('FIFO推算_分摊明细.csv',['操作日志ID','商品编码','节点','操作时间','分配入库单','入库时间','分配数量','入库累计小时','推算方式'],[[r[k] for k in ('eventId','sku','stage','time','inboundDoc','inbound','qty','hours','method')] for r in report['allocations']])
    export_csv('FIFO推算_未分配操作.csv',['日志ID','商品编码','节点','时间','剩余数量','原因'],[[r[k] for k in ('eventId','sku','stage','time','qty','reason')] for r in report['unmatched']])
    export_csv('FIFO推算_批次时效.csv',['入库单','款式','商品编码','规格','流程标识','原入库件数','入库冲减','采购退货暂扣','净入库件数','入库时间','质检完成时间','质检覆盖件数','入库至质检小时','车标推算完成时间','车标推算覆盖件数','入库至车标推算小时','上架推算完成时间','上架推算覆盖件数','入库至上架推算小时','36H达标暂算件数','推算超时已上架','推算超时未上架','已上架','待上架','状态','备注'],[[b['inboundDoc'],b['style'],b['sku'],b['spec'],b['route'],b['grossQty'],b['inboundAdjustQty'],b['returnQty'],b['qty'],b['inbound'],b['stages']['qc'].get('finishedAt'),b['stages']['qc']['qty'],b['stages']['qc']['avg'],b['stages']['car']['finishedAt'],b['stages']['car']['qty'],b['stages']['car']['avg'],b['stages']['shelf']['finishedAt'],b['stages']['shelf']['qty'],b['stages']['shelf']['avg'],b['metrics']['good'],b['metrics']['lateDone'],b['metrics']['lateOpen'],b['metrics']['doneQty'],b['metrics']['openQty'],b['assessmentStatus'],'；'.join(b['issues'])] for b in report['batches']])
    print(json.dumps({'batches':len(report['batches']),'allocations':len(report['allocations']),
        'unmatched':len(report['unmatched']),'summary':report['summary'],'alertPreviews':len(report['alerts'])},ensure_ascii=False))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
