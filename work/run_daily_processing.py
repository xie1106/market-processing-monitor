"""Refresh, validate, publish local dashboard, prepare and optionally send daily report."""
import argparse,json,os,shutil,subprocess,sys
from pathlib import Path
from datetime import datetime
from sync_jst_processing import CHINA,save,date_text
from daily_processing_report import make_report,previous_day_cutoff,delivery_key,report_directory

ROOT=Path(__file__).resolve().parent.parent
NODE=Path('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe')
JST_CONFIG=Path('C:/Users/Administrator/Documents/Codex/2026-12-07/new-chat-3/.private/jst-config.json')

def validate(report):
    if not report.get('apiScanComplete'):raise ValueError('Incomplete API scan')
    for b in report['batches']:
        done=sum(e['qty'] for e in b['allocations']['shelf'])
        good=sum(e['qty'] for e in b['allocations']['shelf'] if e['hours']<=36)
        m=b['metrics']
        if b['qty']<0 or done>b['qty']+1e-7 or abs(good-m['good'])>1e-7:raise ValueError('Batch quantity check failed')
        if abs(b['qty']-m['good']-m['lateDone']-m['lateOpen']-m['observing'])>1e-7:raise ValueError('Batch partition check failed')
    if abs(sum(b['qty'] for b in report['batches'])-report['summary']['qty'])>1e-7:raise ValueError('Summary quantity check failed')
    daily=make_report(report)
    if abs(daily['totalOverdue']-report['summary']['lateOpen'])>1e-7:raise ValueError('Daily overdue quantity check failed')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--send',action='store_true');parser.add_argument('--no-refresh',action='store_true',help='仅验证现有快照与生成预览，不可发送');parser.add_argument('--previous-day',action='store_true',help='以北京时间前一天23:59:59为截止，供每天11点日报使用');args=parser.parse_args()
    if args.no_refresh and args.send:raise ValueError('不能发送未刷新的旧快照')
    os.chdir(ROOT);live=ROOT/'work/jst-live';stamp=datetime.now(CHINA).strftime('%Y%m%d-%H%M%S')
    cutoff=previous_day_cutoff() if args.previous_day else None
    run=live/'daily-runs'/stamp;run.mkdir(parents=True,exist_ok=False)
    lock=live/'daily-run.lock'
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:raise ValueError('上一次任务锁仍存在；请先确认任务状态，避免重复运行')
    os.write(fd,str(os.getpid()).encode());os.close(fd)
    def call(command):
        with (run/'steps.log').open('a',encoding='utf8') as log:
            result=subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,env={**os.environ,'PYTHONIOENCODING':'utf-8'})
        if result.returncode:raise ValueError('更新步骤失败：'+Path(command[1]).name+'；详见本机steps.log')
    try:
        save(run/'status.json',{'status':'running','startedAt':date_text(datetime.now(CHINA))})
        # Retry partial delivery using its saved cutoff and payload, never a new snapshot.
        if args.send:
            from daily_processing_report import send_report,read_config
            read_config() # Fail before API refresh if the new destination is not ready.
            state_path=live/'dingtalk-daily-state.json'
            state=json.loads(state_path.read_text(encoding='utf8')) if state_path.exists() else {'runs':{}}
            key=delivery_key(args.previous_day)
            previous=state['runs'].get(key)
            if previous and previous.get('complete'):
                save(run/'status.json',{'status':'already_sent','asOf':previous['asOf']});print('今日正式日报已发送，不重复发送。');return
            if previous and previous.get('sent'):
                dest=report_directory(previous['asOf'],args.previous_day)
                report=json.loads((dest/'report.json').read_text(encoding='utf8'))
                messages=json.loads((dest/'dingtalk-preview.json').read_text(encoding='utf8'))
                if report['asOf']!=previous['asOf']:raise ValueError('部分发送的原始快照不匹配，停止续发')
                result=send_report(report,messages,state_path)
                save(run/'status.json',result);print(json.dumps(result,ensure_ascii=False));return
        if not args.no_refresh:call([sys.executable,'work/refresh_jst_dashboard.py',str(JST_CONFIG)]+(['--end',cutoff] if cutoff else []))
        call([sys.executable,'work/build_jst_fifo.py'])
        report=json.loads((live/'fifo-report.json').read_text(encoding='utf8'));validate(report)
        if cutoff and report['asOf']!=cutoff:raise ValueError('昨日截止与构建快照不一致，停止发布发送')
        if not args.no_refresh:
            refresh=json.loads((live/'refresh-staging/refresh-status.json').read_text(encoding='utf8'))
            if not refresh.get('complete') or refresh['cutoff']!=report['asOf']:raise ValueError('完整同步状态与数据截止不一致')
            for filename in ('inbound.json','enrolment.json','nodes.json','returns.json','return-evidence.json'):
                source=json.loads((live/filename).read_text(encoding='utf8'))
                if source['query_end']!=report['asOf']:raise ValueError('数据源截止不一致：'+filename)
            report['refreshedAt']=refresh['checkedAt']
            report['reportMode']='previous-day' if args.previous_day else 'live'
            save(live/'fifo-report.json',report)
        call([str(NODE),'work/build_processing_sla_page.mjs'])
        call([sys.executable,'work/package_processing_dashboard.py'])
        if not args.no_refresh and (ROOT/'work/publish-config.json').exists():
            call([sys.executable,'work/publish_processing_dashboard.py','--publish','--wait'])
        call([sys.executable,'work/daily_processing_report.py'])
        if args.send:call([sys.executable,'work/daily_processing_report.py','--send'])
        result={'status':'complete','finishedAt':date_text(datetime.now(CHINA)),'asOf':report['asOf'],'reportMode':report.get('reportMode','live'),'dingtalkRequested':args.send,'summary':make_report(report)['summary']}
        save(run/'status.json',result);print(json.dumps(result,ensure_ascii=False))
    except Exception:
        save(run/'status.json',{'status':'failed','at':date_text(datetime.now(CHINA))});raise
    finally:lock.unlink(missing_ok=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    try:main()
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
