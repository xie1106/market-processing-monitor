"""Reconcile only explicit receipt + SKU links; never allocate a shared box by FIFO."""
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys

from sync_jst_processing import save, parse_date, date_text, CHINA
from refresh_jst_partial import export_csv

ROOT=Path(__file__).resolve().parent
LIVE=ROOT/'jst-live'
OUT=ROOT.parent/'outputs'/'2026-12-12-processing-sla'
OP_NAMES={'质检':'质检','CustomerType_17':'外采挂吊牌（不用质检）',
          'CustomerType_3':'车标（1个）','CustomerType_13':'车标（2个）'}
SHELVES={'Shelve','InShelve','PackShelve','InoutSkuShelve','一键上架','InitShelve'}
STAGES={'qc':'入库至质检','car':'入库至车标','shelf':'入库至上架'}


def load(name):
    return json.loads((LIVE/name).read_text(encoding='utf-8'))


def hours(start,end):
    return (parse_date(end)-parse_date(start)).total_seconds()/3600


def aggregate(batches):
    result={k:0 for k in ('qty','unknownQty','assessedQty','good','due','lateDone','lateOpen','observing')}
    stages={}
    for batch in batches:
        for key in result:
            result[key]+=batch['metrics'][key]
        for key,stage in batch['stages'].items():
            if stage['qty']<=0:
                continue
            target=stages.setdefault(key,{'qty':0,'hoursQty':0})
            target['qty']+=stage['qty']
            target['hoursQty']+=stage['hoursQty']
    for stage in stages.values():
        stage['avg']=stage['hoursQty']/stage['qty']
    result['stages']=stages
    result['rate']=result['good']/result['due'] if result['due'] and result['unknownQty']==0 else None
    result['batches']=len(batches)
    return result


def build_report(inbound,enrolment,nodes):
    assert inbound['inbound_pages_complete'] and enrolment['complete'] and nodes['complete']
    assert inbound['query_start']==enrolment['query_start']==nodes['query_start']
    assert inbound['query_end']==enrolment['query_end']==nodes['query_end']
    asof=inbound['query_end']
    flags=defaultdict(set)
    for row in enrolment['rows']:
        if row['type']=='CustomerType_17' and not str(row.get('remark') or '').startswith(OP_NAMES['CustomerType_17']):
            raise ValueError('挂吊牌自定义操作代码与已验证名称不一致')
        flags[str(row['sku_id'])].add('需质检' if row['type']=='质检' else '免质检')
    batches={}
    for order in inbound['orders']:
        for item in order['items']:
            sku=str(item['sku_id'])
            if sku not in flags:
                continue
            key=(str(order['io_id']),sku)
            if key not in batches:
                routes=flags[sku]
                batches[key]={'id':key[0]+'|'+sku,'inboundDoc':key[0], 'purchaseDoc':str(order['po_id']),
                    'sku':sku,'style':str(item['i_id']),'spec':item.get('properties_value'),
                    'inbound':order['io_date'],'warehouse':order.get('warehouse'),
                    'wmsCompany':str(order.get('wms_co_id')),'qty':0,
                    'route':next(iter(routes)) if len(routes)==1 else '流程待分批',
                    'events':{'qc':[],'tag':[],'car':[],'shelf':[]},'issues':[]}
            batches[key]['qty']+=float(item['qty'])
    unassigned=[]
    all_rows={}
    for row in enrolment['rows']+nodes['rows']:
        key=str(row['autoid'])
        if key in all_rows and all_rows[key]!=row:
            raise ValueError('同一日志ID内容冲突')
        all_rows[key]=row
    box_docs=defaultdict(set)
    for row in nodes['rows']:
        if row['type']=='In' and (str(row.get('remark')),str(row['sku_id'])) in batches and row.get('pack_id'):
            box_docs[str(row['pack_id'])].add(str(row['remark']))
    for row in sorted(all_rows.values(),key=lambda r:(r['created'],str(r['autoid']))):
        kind=row['type']
        stage='qc' if kind=='质检' else 'tag' if kind=='CustomerType_17' else 'car' if kind in ('CustomerType_3','CustomerType_13') else 'shelf' if kind in SHELVES else None
        if stage is None:
            continue
        if kind.startswith('CustomerType_') and not str(row.get('remark') or '').startswith(OP_NAMES[kind]):
            raise ValueError('自定义操作代码与已验证名称不一致')
        event={'id':str(row['autoid']),'sku':str(row['sku_id']),'type':kind,
               'op':OP_NAMES.get(kind,row.get('type_description') or kind),
               'time':row['created'],'qty':float(row['qty']),'doc1':row.get('id1'),
               'doc2':row.get('id2'),'box':row.get('pack_id'),'bin':row.get('bin'),
               'remark':row.get('remark'),'stage':stage}
        key=(str(row.get('id1')),event['sku'])
        if key in batches and str(row.get('owner_co_id'))==batches[key]['wmsCompany']:
            batches[key]['events'][stage].append(event)
        else:
            event['reason']='缺少入库单号，不能确认所属批次' if not row.get('id1') else '单据字段未匹配本月采购入库单及商品'
            if stage=='shelf' and str(row.get('pack_id')) in box_docs:
                event['reason']='来源箱被 '+str(len(box_docs[str(row['pack_id'])]))+' 张入库单共用，箱号不能代替批次单号'
            unassigned.append(event)
    unassigned_shelf_skus={r['sku'] for r in unassigned if r['stage']=='shelf'}
    for batch in batches.values():
        stages={}
        for name,label in STAGES.items():
            events=batch['events'][name]
            qty=sum(e['qty'] for e in events)
            invalid=any(e['qty']<=0 or hours(batch['inbound'],e['time'])<0 for e in events) or qty>batch['qty']
            if invalid:
                batch['issues'].append(label+'存在负数调整、时间倒置或重复加工数量，需要核对')
            valid=events if not invalid else []
            covered=sum(e['qty'] for e in valid)
            weighted=sum(e['qty']*hours(batch['inbound'],e['time']) for e in valid)
            stages[name]={'label':label,'qty':covered,'hoursQty':weighted,
                'avg':weighted/covered if covered else None,'valid':not invalid,
                'finishedAt':max(e['time'] for e in valid) if valid and covered==batch['qty'] else None}
        batch['stages']=stages
        batch['scopeConfirmed']=stages['qc']['qty']>0 or any(e['qty']>0 and e['time']<=batch['inbound'] for e in batch['events']['tag'])
        if stages['qc']['qty']>0:
            batch['route']='需质检'
        shelf=stages['shelf']
        shelf_complete=shelf['valid'] and (shelf['qty']==batch['qty'] or batch['sku'] not in unassigned_shelf_skus)
        assessed=batch['scopeConfirmed'] and shelf_complete and batch['qty']>0
        elapsed=hours(batch['inbound'],asof)
        due=elapsed>36
        ontime=sum(e['qty'] for e in batch['events']['shelf'] if 0<=hours(batch['inbound'],e['time'])<=36) if shelf['valid'] else 0
        late_done=shelf['qty']-ontime if shelf['valid'] else 0
        batch['metrics']={'qty':batch['qty'],'unknownQty':0 if assessed else batch['qty'],
            'assessedQty':batch['qty'] if assessed else 0,'good':ontime if assessed and due else 0,
            'due':batch['qty'] if assessed and due else 0,'lateDone':late_done if assessed else 0,
            'lateOpen':batch['qty']-shelf['qty'] if assessed and due else 0,
            'observing':batch['qty'] if not due else 0}
        batch['assessmentStatus']='可考核' if assessed else '批次关联待核对'
        if not batch['scopeConfirmed']:
            batch['issues'].append('商品编码命中指定动作，但此入库批次的筛选动作尚未直接关联')
        if not shelf_complete:
            batch['issues'].append('存在同商品未关联上架日志，不将剩余数量直接判为超时未上架')
        batch['unassignedCarCount']=sum(r['sku']==batch['sku'] and r['stage']=='car' for r in unassigned)
        batch['unassignedShelfCount']=sum(r['sku']==batch['sku'] and r['stage']=='shelf' for r in unassigned)
    ordered=sorted(batches.values(),key=lambda b:(b['inbound'],b['inboundDoc'],b['sku']))
    daily=[]
    for day in sorted({b['inbound'][:10] for b in ordered}):
        daily.append({'day':day,**aggregate([b for b in ordered if b['inbound'].startswith(day)])})
    summary=aggregate(ordered)
    return {'source':'聚水潭官方采购入库及WMS工作日志API','asOf':asof,
        'queryStart':inbound['query_start'],'apiScanComplete':True,'monthlyAssessmentComplete':summary['unknownQty']==0,
        'builtAt':date_text(datetime.now(CHINA)), 'inboundOrders':len(inbound['orders']),
        'inboundItemRows':sum(len(o['items']) for o in inbound['orders']),
        'eligibleSkuCount':len(flags),'enrolmentRows':len(enrolment['rows']),'nodeRows':len(nodes['rows']),
        'operationCounts':dict(Counter(r['type'] for r in all_rows.values())),
        'unassignedCounts':dict(Counter(r['stage'] for r in unassigned)),
        'sharedBoxes':[{'box':box,'inboundOrders':len(docs)} for box,docs in box_docs.items() if len(docs)>1],
        'scopeNote':'仅按本次查询区间内出现两个指定动作的商品编码筛选采购入库；跨月前置动作与未明确关联的批次仍需核对。',
        'batches':ordered,'unassignedLogs':unassigned,'summary':summary,'daily':daily}


def main():
    report=build_report(load('inbound.json'),load('enrolment.json'),load('nodes.json'))
    save(LIVE/'processing-report.json',report)
    save(OUT/'真实API批次核对.json',report)
    header=['入库日期','候选入库件数','待核对件数','可考核件数','已确认36H达标件数','已确认考核分母','整日达标率','入库至质检小时','质检覆盖件数','入库至车标小时','车标覆盖件数','入库至上架小时','上架覆盖件数']
    def stage(r,k,v):return r['stages'].get(k,{}).get(v,'')
    export_csv('真实API_每日加工时效.csv',header,[[r['day'],r['qty'],r['unknownQty'],r['assessedQty'],r['good'],r['due'],r['rate'] if r['rate'] is not None else '待核对',stage(r,'qc','avg'),stage(r,'qc','qty'),stage(r,'car','avg'),stage(r,'car','qty'),stage(r,'shelf','avg'),stage(r,'shelf','qty')] for r in report['daily']])
    export_csv('真实API_批次加工时效.csv',['入库单','款式','商品编码','规格','候选流程','入库件数','入库时间','质检完成时间','质检覆盖件数','入库至质检小时','车标完成时间','车标覆盖件数','入库至车标小时','上架完成时间','上架覆盖件数','入库至上架小时','考核状态','待核对原因'],[[b['inboundDoc'],b['style'],b['sku'],b['spec'],b['route'],b['qty'],b['inbound'],b['stages']['qc']['finishedAt'],b['stages']['qc']['qty'],b['stages']['qc']['avg'],b['stages']['car']['finishedAt'],b['stages']['car']['qty'],b['stages']['car']['avg'],b['stages']['shelf']['finishedAt'],b['stages']['shelf']['qty'],b['stages']['shelf']['avg'],b['assessmentStatus'],'；'.join(b['issues'])] for b in report['batches']])
    export_csv('真实API_未关联操作日志.csv',['日志ID','商品编码','操作','数量','时间','单据字段1','单据字段2','来源箱号','仓位','未关联原因'],[[r[k] for k in ('id','sku','op','qty','time','doc1','doc2','box','bin','reason')] for r in report['unassignedLogs']])
    print(json.dumps({k:report[k] for k in ('inboundOrders','eligibleSkuCount','enrolmentRows','nodeRows','unassignedCounts','summary')},ensure_ascii=False))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
