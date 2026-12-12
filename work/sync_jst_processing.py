"""Fetch procurement receipts through documented, read-only JST APIs.

Credentials stay in the existing local configuration, never in exported data.
The WMS log probe is separate; access denials stop the current scan.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

CHINA = timezone(timedelta(hours=8))
INBOUND = '/open/webapi/wmsapi/purchasein/purchaseinquery'
WORKLOG = '/open/webapi/wmsapi/worklog/getworklog'
PURCHASEOUT = '/open/purchaseout/query'
PACKSTOCK = '/open/webapi/wmsapi/pack/pagequerypackanditems'
ALLOWED = {INBOUND, WORKLOG, PURCHASEOUT, PACKSTOCK}


class SyncError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse_date(value):
    return datetime.fromisoformat(value.replace('T', ' ')).replace(tzinfo=CHINA)


def date_text(value):
    return value.astimezone(CHINA).strftime('%Y-%m-%d %H:%M:%S')


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


class Client:
    def __init__(self, config):
        data = json.loads(Path(config).read_text(encoding='utf-8-sig'))
        self.auth = {k: data.get(k) for k in ['app_key', 'app_secret', 'access_token']}
        if any(not isinstance(v, str) or not v.strip() for v in self.auth.values()):
            raise SyncError('本机配置缺少有效授权字段')
        self.opener = build_opener(NoRedirect)
        self.last_request = 0
        self.cache_dir = None
        self.last_error = None
        self.last_response_meta = None

    def call(self, path, biz):
        if path not in ALLOWED:
            raise SyncError('未列入只读接口清单')
        cache_key = hashlib.sha256((path + json.dumps(biz, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
        cached = self.cache_dir / (cache_key + '.json') if self.cache_dir else None
        if cached and cached.exists():
            return json.loads(cached.read_text(encoding='utf-8'))['response']
        for attempt in range(3):
            time.sleep(max(0, self.last_request + 3.0 - time.monotonic()))
            params = {'app_key': self.auth['app_key'], 'access_token': self.auth['access_token'],
                      'timestamp': str(int(time.time())), 'charset': 'utf-8', 'version': '2',
                      'biz': json.dumps(biz, ensure_ascii=False, separators=(',', ':'))}
            ordered = ''.join(k + params[k] for k in sorted(params) if params[k] != '')
            params['sign'] = hashlib.md5((self.auth['app_secret'] + ordered).encode()).hexdigest()
            request = Request('https://openapi.jushuitan.com' + path,
                              data=urlencode(params).encode(),
                              headers={'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8'})
            self.last_request = time.monotonic()
            try:
                with self.opener.open(request, timeout=35) as response:
                    self.last_response_meta = {k.lower(): v for k, v in response.headers.items()
                        if k.lower() in {'date', 'server', 'age', 'via', 'x-cache',
                                         'x-cache-lookup', 'x-request-id', 'request-id', 'trace-id'}}
                    result = json.load(response)
            except HTTPError as error:
                if error.code in (429, 502, 503, 504) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise SyncError('接口HTTP错误 ' + str(error.code)) from None
            except (URLError, TimeoutError):
                if attempt < 2:
                    continue
                raise SyncError('接口网络连接失败') from None
            if not isinstance(result, dict):
                raise SyncError('接口响应格式异常')
            if result.get('code') not in (0, '0'):
                message = str(result.get('msg') or result.get('message') or '')
                for value in self.auth.values():
                    message = message.replace(value, '[REDACTED]')
                safe_code = str(result.get('code'))
                if not safe_code.lstrip('-').isdigit():
                    safe_code = 'unknown'
                request_id = result.get('request_id') or result.get('requestId')
                if request_id is not None:
                    request_id = str(request_id)[:200]
                    for value in self.auth.values():
                        request_id = request_id.replace(value, '[REDACTED]')
                self.last_error = {'checked_at': date_text(datetime.now(CHINA)),
                    'endpoint': path, 'query': biz, 'code': safe_code,
                    'message': message[:300], 'request_id': request_id,
                    'app_key_last4': self.auth['app_key'][-4:] if len(self.auth['app_key']) >= 8 else '[hidden]'}
                if self.cache_dir:
                    save(self.cache_dir.parent / 'last-api-error.json', self.last_error)
                raise SyncError('聚水潭错误码 ' + safe_code + '：' + message[:300])
            if cached:
                save(cached, {'path': path, 'biz': biz, 'received_at': date_text(datetime.now(CHINA)), 'response': result})
            return result


def fetch_inbound(client, start, end, output):
    orders = {}
    windows = []
    cursor = start
    requests = 0
    while cursor <= end:
        window_end = min(end, cursor + timedelta(days=7) - timedelta(seconds=1))
        window = {'start': date_text(cursor), 'end': date_text(window_end), 'pages': 0, 'complete': False}
        seen_pages = set()
        for page in range(1, 501):
            try:
                response = client.call(INBOUND, {'date_type': 2,
                    'modified_begin': date_text(cursor), 'modified_end': date_text(window_end),
                    'page_index': page, 'page_size': 50, 'statuss': ['Confirmed', 'Archive']})
            except SyncError:
                save(output / 'inbound-partial.json', {'query_start': date_text(start), 'query_end': date_text(end),
                     'inbound_pages_complete': False, 'windows': windows + [window], 'orders': list(orders.values())})
                raise
            requests += 1
            data = response.get('data')
            if not isinstance(data, dict) or not isinstance(data.get('datas'), list):
                raise SyncError('采购入库分页数据结构异常')
            rows = data['datas']
            signature = tuple((str(row.get('io_id')), str(row.get('ts'))) for row in rows)
            if signature and signature in seen_pages:
                raise SyncError('重复分页，已停止以防漏单或死循环')
            seen_pages.add(signature)
            for row in rows:
                inbound = parse_date(row['io_date'])
                if not cursor <= inbound <= window_end + timedelta(microseconds=999999):
                    raise SyncError('接口返回了查询时间范围以外的入库单')
                key = str(row['io_id'])
                if row.get('status') not in ['Confirmed', 'Archive']:
                    raise SyncError('入库单状态不符合查询条件')
                orders[key] = {k: row.get(k) for k in ['io_id', 'po_id', 'io_date', 'modified',
                    'status', 'wms_co_id', 'wh_id', 'warehouse', 'type', 'ts']}
                orders[key]['items'] = [{k: item.get(k) for k in ['ioi_id', 'sku_id', 'i_id',
                    'qty', 'name', 'properties_value', 'batch_no']} for item in row.get('items', [])]
            window['pages'] += 1
            has_next = data.get('has_next')
            if not isinstance(has_next, bool):
                raise SyncError('接口缺少明确的下一页标志，不能确认完整性')
            print(json.dumps({'window': window['start'][:10], 'page': page,
                              'received': len(rows), 'orders_so_far': len(orders)}, ensure_ascii=False), flush=True)
            if not has_next:
                window['complete'] = True
                break
        if not window['complete']:
            raise SyncError('分页超过上限，未确认完整抓取')
        windows.append(window)
        cursor = window_end + timedelta(seconds=1)
    result = {'source': '聚水潭采购入库API', 'endpoint': INBOUND, 'fetched_at': date_text(datetime.now(CHINA)),
              'query_start': date_text(start), 'query_end': date_text(end), 'inbound_pages_complete': True,
              'full_processing_logs_complete': False, 'requests': requests, 'windows': windows,
              'orders': sorted(orders.values(), key=lambda o: (o['io_date'], str(o['io_id'])))}
    save(output / 'inbound.json', result)
    return result


def probe_logs(client, output):
    try:
        response = client.call(WORKLOG, {'created_date_start': '2026-12-10 00:00:00',
            'created_date_end': '2026-12-10 23:59:59', 'sku_ids': ['860742XL'], 'page_num': 0, 'page_size': 50})
        rows = response.get('data')
        if not isinstance(rows, list):
            raise SyncError('工作日志响应结构异常')
        save(output / 'worklog-probe.json', response)
        state = {'status': 'sample_received' if rows else 'success_no_records', 'rows': len(rows),
                 'operation_counts': dict(Counter(r.get('type') for r in rows)), 'full_month_complete': False}
    except SyncError as error:
        state = {'status': 'blocked', 'reason': str(error), 'full_month_complete': False}
    state.update(endpoint=WORKLOG, checked_at=date_text(datetime.now(CHINA)))
    save(output / 'worklog-status.json', state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, help='本机已有授权配置；不会复制或输出密钥')
    parser.add_argument('--start', default='2026-12-01 00:00:00')
    parser.add_argument('--end', required=True)
    parser.add_argument('--output', default='work/jst-live')
    parser.add_argument('--probe-log', action='store_true')
    args = parser.parse_args()
    client = Client(args.config)
    start, end = parse_date(args.start), parse_date(args.end)
    if start > end:
        raise SyncError('开始时间晚于结束时间')
    output = Path(args.output)
    client.cache_dir = output / 'pages'
    try:
        result = fetch_inbound(client, start, end, output)
    except SyncError as error:
        failure = {'status': 'blocked', 'checked_at': date_text(datetime.now(CHINA)),
                   'query_start': date_text(start), 'query_end': date_text(end),
                   'full_processing_logs_complete': False, 'reason': str(error)}
        save(output / 'sync-failure.json', failure)
        print(json.dumps(failure, ensure_ascii=False, indent=2), flush=True)
        return 1
    report = {k: v for k, v in result.items() if k != 'orders'}
    report.update(order_count=len(result['orders']),
                  item_rows=sum(len(o['items']) for o in result['orders']))
    if args.probe_log:
        report['worklog'] = probe_logs(client, output)
    save(output / 'sync-report.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        sys.exit(main())
    except (SyncError, ValueError, OSError, KeyError):
        print('同步未完整完成，请检查接口状态及本机配置。未覆盖已有完整结果。', file=sys.stderr)
        sys.exit(1)
