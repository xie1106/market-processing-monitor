"""Daily 36H FIFO report; preview by default, explicit --send posts to DingTalk."""
import argparse, base64, csv, hashlib, hmac, io, json, os, time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode
from urllib.request import Request, urlopen
from sync_jst_processing import CHINA, parse_date, date_text, save

ROOT=Path(__file__).resolve().parent.parent
PRIVATE=ROOT/'.private'/'dingtalk-config.json'

def make_report(source,month=None):
    if not source.get('apiScanComplete'):raise ValueError('数据抓取未完成，禁止发送')
    asof=source['asOf'];month=month or asof[:7]
    batches=[b for b in source['batches'] if b['qty']>0]
    def measure(bs):
        net=sum(b['qty'] for b in bs)
        good=sum(e['qty'] for b in bs for e in b['allocations']['shelf'] if e['hours']<=36)
        return {'net':net,'good':good,'rate':good/net if net else None}
    details=[]
    for b in batches:
        done=sum(e['qty'] for e in b['allocations']['shelf']);open_qty=max(0,b['qty']-done)
        elapsed=(parse_date(asof)-parse_date(b['inbound'])).total_seconds()/3600
        if open_qty<=0 or elapsed<=36:continue
        details.append({'month':b['inbound'][:7],'style':b['style'],'sku':b['sku'],'spec':b.get('spec') or '',
            'inboundDoc':b['inboundDoc'],'inbound':b['inbound'],'qty':open_qty,'elapsedHours':elapsed,
            'qcAt':b['stages']['qc'].get('finishedAt') or '',
            'carAt':b['stages']['car'].get('finishedAt') or '',
            'lastShelfAt':max((e['time'] for e in b['allocations']['shelf']),default='')})
    details.sort(key=lambda b:(b['inbound'],b['sku'],b['inboundDoc']))
    current=measure([b for b in batches if b['inbound'].startswith(month)])
    current['overdue']=sum(b['qty'] for b in details if b['month']==month)
    previous=sum(b['qty'] for b in details if b['month']<month)
    return {'asOf':asof,'month':month,'hours':36,'summary':current,'priorMonthOverdue':previous,
        'totalOverdue':current['overdue']+previous,'details':details}

def fmt(n):return f'{n:,.2f}'.rstrip('0').rstrip('.')
def safe(s):return str(s).replace('\n',' ').replace('\r',' ').replace('`','').replace('*','').replace('#','')

def detail_link(report):
    config=ROOT/'work/publish-config.json'
    if not config.exists():return None
    base=json.loads(config.read_text(encoding='utf8'))['siteUrl'].rstrip('/')+'/'
    return base+'?month='+report['month']+'#overdue=all'

def payloads(report):
    m=report['summary'];rate=f'{100*m["rate"]:.1f}%' if m['rate'] is not None else '—'
    title='市场货加工时效日报'
    link=detail_link(report)
    if not link:raise ValueError('尚未配置超时未上架商品明细链接')
    summary=['**'+title+'**', f'数据截止：{report["asOf"][:16]}',
        f'**36小时达标率：{rate}**',f'**超时未上架：{fmt(m["overdue"])}件**',
        '[超时未上架商品明细链接]('+link+')']
    return [{'msgtype':'markdown','markdown':{'title':title,'text':'\n\n'.join(summary)}}]

def read_config():
    config=json.loads(PRIVATE.read_text(encoding='utf-8-sig')) if PRIVATE.exists() else {}
    webhook=os.getenv('DINGTALK_WEBHOOK') or config.get('webhook')
    secret=os.getenv('DINGTALK_SECRET') or config.get('secret')
    if not webhook:raise ValueError('尚未配置目标钉钉群机器人Webhook')
    endpoint=urlparse(webhook)
    if endpoint.scheme!='https' or endpoint.hostname!='oapi.dingtalk.com' or endpoint.path!='/robot/send' or not parse_qs(endpoint.query).get('access_token'):
        raise ValueError('钉钉Webhook格式无效')
    return webhook,secret

def send_report(report,messages,state_path,transport=None):
    webhook,secret=read_config()
    now=datetime.now(CHINA)
    age=(now-parse_date(report['asOf'])).total_seconds()
    if age<0 or age>7200:raise ValueError('数据截止超过两小时，必须先完整更新后再发送')
    state=json.loads(state_path.read_text(encoding='utf8')) if state_path.exists() else {'runs':{}}
    run_key=now.strftime('%Y-%m-%d')+'-19:00-36H'
    run=state['runs'].setdefault(run_key,{'sent':[],'asOf':report['asOf']})
    if run.get('complete'):return {'status':'already_sent','date':run_key}
    if run['sent'] and run['asOf']!=report['asOf']:raise ValueError('当日日报部分已发送，需使用原快照续发，避免混入不同数据')
    for i,msg in enumerate(messages):
        digest=hashlib.sha256(json.dumps(msg,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if digest in run['sent']:continue
        url=webhook
        if secret:
            timestamp=str(int(time.time()*1000));sign=base64.b64encode(hmac.new(secret.encode(),(timestamp+'\n'+secret).encode(),hashlib.sha256).digest()).decode()
            url+='&'+urlencode({'timestamp':timestamp,'sign':sign})
        try:
            req=Request(url,data=json.dumps(msg,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'},method='POST')
            if transport:reply=transport(req)
            else:
                with urlopen(req,timeout=20) as response:reply=json.load(response)
        except Exception:raise ValueError('钉钉发送请求失败；未记录成功，请检查网络和机器人配置') from None
        if reply.get('errcode')!=0:raise ValueError('钉钉发送失败，错误码 '+str(reply.get('errcode')))
        run['sent'].append(digest);save(state_path,state)
        if not transport and i<len(messages)-1:time.sleep(3.2)
    run['complete']=True;run['completedAt']=date_text(now);save(state_path,state)
    return {'status':'sent','messages':len(messages),'asOf':report['asOf']}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--send',action='store_true');parser.add_argument('--input',default='work/jst-live/fifo-report.json');args=parser.parse_args()
    source=json.loads((ROOT/args.input).read_text(encoding='utf8'));r=make_report(source)
    dest=ROOT/'outputs/daily-reports'/r['asOf'][:10];dest.mkdir(parents=True,exist_ok=True)
    messages=payloads(r);save(dest/'report.json',r);save(dest/'dingtalk-preview.json',messages)
    (dest/'钉钉日报预览.md').write_text('\n\n---\n\n'.join(m['markdown']['text'] for m in messages),encoding='utf8')
    fields={'month':'入库月份','style':'款号','sku':'商品编码','spec':'规格','inboundDoc':'入库单','inbound':'入库时间','qty':'超时未上架件数','elapsedHours':'已入库小时','qcAt':'质检全部完成时间','carAt':'车标全部完成时间','lastShelfAt':'最近上架时间'}
    with (dest/'超时未上架明细.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow([*fields.values(),'考核标准小时','数据截止时间'])
        for b in r['details']:w.writerow([*(b[k] for k in fields),36,r['asOf']])
    status=send_report(r,messages,ROOT/'work/jst-live/dingtalk-daily-state.json') if args.send else {'status':'preview','messages':len(messages)}
    print(json.dumps({**status,'summary':r['summary'],'totalOverdue':r['totalOverdue'],'detailBatches':len(r['details'])},ensure_ascii=False))

if __name__=='__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf8')
    try:main()
    except Exception as e:
        print(str(e) if isinstance(e,ValueError) else '日报生成或发送未完成，请检查本机运行日志',file=sys.stderr);sys.exit(1)
