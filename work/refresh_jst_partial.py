"""Publish acquired API records without inferring missing batch associations."""
import csv
import json
from pathlib import Path

from sync_jst_processing import save, parse_date

ROOT = Path(__file__).resolve().parent
LIVE = ROOT / 'jst-live'
OUT = ROOT.parent / 'outputs' / '2026-12-12-processing-sla'


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def export_csv(name, header, rows):
    def safe(value):
        value = '' if value is None else str(value)
        return "'" + value if value.startswith(('=', '+', '-', '@')) else value
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows([[safe(v) for v in row] for row in rows])


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    source = load(ROOT / 'sla_source.json')
    eligible = {e['sku'] for e in source['events']
                if e['op'] in ('质检', '外采挂吊牌（不用质检）')}
    scan = load(LIVE / 'inbound.json') if (LIVE / 'inbound.json').exists() else load(LIVE / 'inbound-partial.json')
    enrolment = load(LIVE / 'enrolment.json') if (LIVE / 'enrolment.json').exists() else None
    nodes = load(LIVE / 'nodes.json') if (LIVE / 'nodes.json').exists() else None
    if enrolment and enrolment.get('complete'):
        eligible = {str(r['sku_id']) for r in enrolment['rows']}
    inbound_complete = scan.get('inbound_pages_complete', False)
    logs_complete = bool(enrolment and enrolment.get('complete') and nodes and nodes.get('complete'))
    orders = {str(o['io_id']): o for o in scan['orders']}
    scanned_ids = set(orders)
    known = load(LIVE / 'known-inbound.json')['data']['datas']
    for order in known:
        orders.setdefault(str(order['io_id']), order)
    logs = load(LIVE / 'logs.json')['data']
    sample_order = orders['7631567']
    sample_item = next(i for i in sample_order['items'] if i['sku_id'] == '860742XL')
    qc = next(r for r in logs if r['type'] == '质检' and str(r['id1']) == '7631567'
              and r['sku_id'] == '860742XL')
    sample = {
        'inboundDoc': '7631567', 'purchaseDoc': str(sample_order['po_id']),
        'style': str(sample_item['i_id']), 'sku': sample_item['sku_id'],
        'spec': sample_item['properties_value'], 'qty': sample_item['qty'],
        'inbound': sample_order['io_date'], 'qc': qc['created'], 'qcQty': qc['qty'],
        'inboundToQcHours': (parse_date(qc['created'])-parse_date(sample_order['io_date'])).total_seconds()/3600,
        'inboundSource': '聚水潭采购入库API', 'qcSource': '聚水潭工作日志API',
        'carMatchStatus': '已取得同商品车标日志，但缺少批次单号，未确认所属入库批次',
        'shelfMatchStatus': '该商品仅查询12月10日的日志，未取得完整上架记录',
        'includedInMonthlyRate': False,
    }
    candidates = []
    for order in orders.values():
        for item in order['items']:
            if str(item['sku_id']) not in eligible:
                continue
            candidates.append({
                'inboundDoc': str(order['io_id']), 'purchaseDoc': str(order['po_id']),
                'itemId': str(item['ioi_id']), 'sku': str(item['sku_id']),
                'style': str(item['i_id']), 'spec': item.get('properties_value'),
                'qty': item['qty'], 'inbound': order['io_date'],
                'warehouse': order.get('warehouse'),
                'source': '日期分页' if str(order['io_id']) in scanned_ids else '单据样本查询',
                'matchStatus': '入库及质检已核对，上架待核对' if str(order['io_id']) == '7631567'
                    and item['sku_id'] == '860742XL' else '仅商品编码命中，筛选动作所属批次待核对',
            })
    candidates.sort(key=lambda r: (r['inbound'], r['inboundDoc'], r['sku']))
    failure = load(LIVE / 'sync-failure.json')
    dated = [r for r in candidates if r['source'] == '日期分页']
    status = {
        'status': 'logs_fetched' if logs_complete else 'inbound_complete_logs_pending' if inbound_complete else 'blocked',
        'checkedAt': (nodes or enrolment or scan).get('checked_at', scan.get('fetched_at', failure['checked_at'])),
        'timezone': 'Asia/Shanghai',
        'requestedStart': scan['query_start'], 'requestedEnd': scan['query_end'],
        'monthlySyncComplete': inbound_complete and logs_complete, 'inboundComplete': inbound_complete,
        'enrolmentComplete': bool(enrolment and enrolment.get('complete')), 'nodesComplete': bool(nodes and nodes.get('complete')),
        'enrolmentLogCount': len(enrolment['rows']) if enrolment else 0,
        'nodeLogCount': len(nodes['rows']) if nodes else 0,
        'candidateSelectionSource': '聚水潭API指定动作日志' if enrolment else '已有Excel指定动作日志',
        'verifiedInboundOrders': len(orders),
        'scanOrderCount': len(scanned_ids), 'separateSampleOrderCount': len(orders)-len(scanned_ids),
        'scanFirstInbound': min(o['io_date'] for o in scan['orders']),
        'scanLastInbound': max(o['io_date'] for o in scan['orders']),
        'scanWindows': scan['windows'], 'candidateRowCount': len(candidates),
        'candidateQty': sum(r['qty'] for r in candidates),
        'scanCandidateRowCount': len(dated), 'scanCandidateQty': sum(r['qty'] for r in dated),
        'operationLogSampleRows': len(logs), 'verifiedSample': sample,
        'partialInboundRows': candidates,
        'apiResults': [
            {'endpoint': '/open/webapi/wmsapi/purchasein/purchaseinquery',
             'successfulScanPages': sum(w['pages'] for w in scan['windows']),
             'lastResultCode': 0 if inbound_complete else 110, 'sampleResultCode': 0},
            {'endpoint': '/open/webapi/wmsapi/worklog/getworklog', 'sampleResultCode': 0,
             'sampleSku': '860742XL', 'sampleDay': '2026-12-10', 'sampleRows': len(logs),
             'fullMonthComplete': False},
        ],
        'blocker': None if inbound_complete else {'code': 110, 'kind': 'IP白名单', 'reportedEgressIp': '183.12.2.206',
                    'reason': failure['reason'],
                    'nextAction': '聚水潭侧核查当前API应用白名单的生效状态；继续使用已保存分页续抓。'},
        'notes': [
            '日期分页已确认完整。' if inbound_complete else '日期分页未抓完，最晚一条日期不是已完整覆盖至该日期。',
            '候选入库明细按两个指定动作的商品编码筛选，未证明每个入库批次都走指定流程。',
            '一张另查入库样本与日期分页按单号去重统计。',
            '缺少完整日志与批次关联，不生成月度达标率，不把缺失节点判为超时。',
            '未修改聚水潭业务数据；未发送钉钉提醒。',
        ],
    }
    if logs_complete:
        status['notes'] = [
            '已完成本次查询区间内采购入库和所选操作类型日志的分页扫描，并按日志ID去重。',
            '白名单后续请求已成功，当前无白名单阻塞。',
            '接口扫描完成不代表缺失的单据关系已补齐；另提供FIFO推算版，期初未校准。',
            '仅统计2026年12月1日起入库且指定动作命中的商品编码；历史入库不纳入。',
            '候选明细为正负净额，FIFO版本只取正数并排除异常商品，不能混用分母。',
            '未修改聚水潭业务数据，未发送钉钉提醒。',
        ]
        status['apiResults'][1]['fullMonthComplete'] = True
        status['verifiedSample']['shelfMatchStatus'] = '本次范围上架日志已取得，但缺少明确入库单关系；另提供FIFO推算'
    save(LIVE / 'integration-status.json', status)
    save(OUT / '聚水潭对接验证.json', status)
    header = ['入库单', '采购单', '入库明细ID', '款式', '商品编码', '规格', '入库件数',
              '入库时间', '仓库', '抓取方式', '关联状态']
    export_csv('部分抓取_候选入库明细.csv', header,
               [[r[k] for k in ('inboundDoc','purchaseDoc','itemId','style','sku','spec','qty',
                                'inbound','warehouse','source','matchStatus')] for r in candidates])
    export_csv('API操作日志样本.csv', ['日志ID','商品编码','操作代码','说明','数量','时间','单据字段1','备注'],
               [[r.get(k) for k in ('autoid','sku_id','type','remark','qty','created','id1','remark')]
                for r in logs])
    export_csv('已验证批次样本.csv', ['入库单','商品编码','入库件数','采购入库时间','质检时间',
               '入库至质检小时','质检来源','车标状态','上架状态','计入月度达标率'],
               [[sample[k] for k in ('inboundDoc','sku','qty','inbound','qc','inboundToQcHours',
                                    'qcSource','carMatchStatus','shelfMatchStatus','includedInMonthlyRate')]])
    print(json.dumps({k: status[k] for k in ('scanOrderCount','separateSampleOrderCount',
          'scanCandidateRowCount','scanCandidateQty','candidateRowCount','candidateQty','checkedAt')},
          ensure_ascii=False))


if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    main()
