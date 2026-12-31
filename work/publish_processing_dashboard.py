"""Publish an explicit allowlist via GitHub Git API; secrets stay local."""
import argparse,base64,hashlib,json,os,sys,time
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parent.parent
AUTH=Path('C:/Users/Administrator/Documents/Codex/2026-12-07/new-chat-3/.private/github-token.txt')

def files_for_publish():
    names=['build_processing_sla_page.mjs','processing_sla_simple.html','sla_simple_view.js','sla_mobile_view.js','sla_help.js',
        'sla_stage_intervals.mjs','sla_tag_matching.mjs','sla_tag_exceptions_view.js','refresh_jst_dashboard.py','sync_jst_processing.py','sync_jst_worklogs.py',
        'sync_jst_returns.py','build_jst_fifo.py','reconcile_jst_processing.py','reconcile_jst_returns.py',
        'reconcile_jst_inbound_adjustments.py','refresh_jst_partial.py','market_goods_scope.json','reviewed_return_groups.json',
        'daily_processing_report.py','run_daily_processing.py','publish_processing_dashboard.py','publish-config.json',
        'package_processing_dashboard.py','monitor-repository-readme.md']
    files={'docs/index.html':(ROOT/'outputs/2026-12-12-processing-sla/index.html').read_bytes(),
        'docs/.nojekyll':b'',
        'README.md':(ROOT/'work/monitor-repository-readme.md').read_bytes(),
        '.gitignore':b'.private/\nwork/jst-live/\nwork/github-auth/\n__pycache__/\n*.pyc\n.env*\noutputs/\n'}
    for name in names:files['work/'+name]=(ROOT/'work'/name).read_bytes()
    # All known application secrets and tokens are checked against every uploaded file.
    secrets=[AUTH.read_text(encoding='utf8').strip()]
    def find(value):
        if isinstance(value,dict):
            for k,v in value.items():
                if isinstance(v,str) and len(v)>8 and any(s in k.lower() for s in ('token','secret','webhook','app_key','appkey')):secrets.append(v)
                else:find(v)
        elif isinstance(value,list):
            for v in value:find(v)
    for p in [*sorted((ROOT/'.private').glob('dingtalk-config*.json')),Path('C:/Users/Administrator/Documents/Codex/2026-12-07/new-chat-3/.private/jst-config.json'),Path('C:/Users/Administrator/Documents/Codex/2026-12-08/new-chat-3/work/github-auth/session.json')]:
        if p.exists():find(json.loads(p.read_text(encoding='utf-8-sig')))
    for name,body in files.items():
        if any(s.encode() in body for s in secrets if s):raise ValueError('Secret detected in '+name)
        if (b'oapi.dingtalk.com/robot/send?'+b'access_token=') in body:raise ValueError('Robot credential URL detected in '+name)
    return files

def main():
    args=argparse.ArgumentParser();args.add_argument('--create',action='store_true');args.add_argument('--publish',action='store_true');args.add_argument('--wait',action='store_true');a=args.parse_args()
    c=json.loads((ROOT/'work/publish-config.json').read_text(encoding='utf8'));files=files_for_publish()
    token=AUTH.read_text(encoding='utf8').strip();base='/repos/'+c['owner']+'/'+c['repository']
    def api(route,method='GET',body=None):
        req=Request('https://api.github.com'+route,headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'market-processing-monitor','Content-Type':'application/json'},method=method,data=json.dumps(body).encode() if body is not None else None)
        for attempt in range(3):
            try:
                with urlopen(req,timeout=60) as res:return json.load(res) if res.status!=204 else {}
            except HTTPError as e:
                if e.code in (502,503,504) and attempt<2:time.sleep(2);continue
                raise ValueError('GitHub '+method+' '+route+' HTTP '+str(e.code)) from None
            except Exception:
                if method=='GET' and attempt<2:time.sleep(2);continue
                raise ValueError('GitHub request failed: '+method+' '+route) from None
    try:repo=api(base)
    except ValueError as e:
        if not a.create or 'HTTP 404' not in str(e):raise
        if not a.publish:print(json.dumps({'preflight':True,'files':len(files),'createRequired':True}));return
        profile=api('/user')
        if profile['login'].lower()!=c['owner'].lower():raise ValueError('Authenticated account mismatch')
        repo=api('/user/repos','POST',{'name':c['repository'],'description':'市场货加工时效监控系统 · FIFO时效统计与钉钉日报','private':False,'auto_init':True})
        time.sleep(3)
    head=api(base+'/git/ref/heads/'+c['branch']);commit=api(base+'/git/commits/'+head['object']['sha'])
    remote=api(base+'/git/trees/'+commit['tree']['sha']+'?recursive=1');known={r['path']:r['sha'] for r in remote['tree']}
    sha=lambda b:hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
    changes=[(name,body) for name,body in files.items() if known.get(name)!=sha(body)]
    if not a.publish:print(json.dumps({'preflight':True,'changed':[n for n,_ in changes],'secretScan':'PASS'}));return
    if changes:
        updates=[]
        for name,body in changes:
            blob=api(base+'/git/blobs','POST',{'content':base64.b64encode(body).decode(),'encoding':'base64'})
            updates.append({'path':name,'mode':'100644','type':'blob','sha':blob['sha']})
        tree=api(base+'/git/trees','POST',{'base_tree':commit['tree']['sha'],'tree':updates})
        latest=api(base+'/git/commits','POST',{'message':'Update market processing monitor and 36H daily report','tree':tree['sha'],'parents':[head['object']['sha']]})
        api(base+'/git/refs/heads/'+c['branch'],'PATCH',{'sha':latest['sha'],'force':False})
        commit_sha=latest['sha']
    else:commit_sha=head['object']['sha']
    try:pages=api(base+'/pages')
    except ValueError as e:
        if 'HTTP 404' not in str(e):raise
        pages=api(base+'/pages','POST',{'source':{'branch':c['branch'],'path':'/docs'},'build_type':'legacy'})
    if pages.get('source')!={'branch':c['branch'],'path':'/docs'}:raise ValueError('Pages source does not match reviewed /docs branch')
    result={'repository':repo['html_url'],'commit':commit_sha,'siteUrl':c['siteUrl'],'changedFiles':len(changes),'secretScan':'PASS'}
    if a.wait:
        target=files['docs/index.html'];verified=False
        for attempt in range(36):
            try:
                build=api(base+'/pages/builds/latest')
                if build.get('status')=='errored':raise ValueError('GitHub Pages build failed')
                if build.get('status')=='built' and build.get('commit')==commit_sha:
                    published=api(base+'/git/trees/'+commit_sha+'?recursive=1')
                    entry=next((e for e in published['tree'] if e['path']=='docs/index.html'),None)
                    if entry and entry['sha']==sha(target):verified=True;break
            except Exception:pass
            print(json.dumps({'waitingForPages':attempt+1}),flush=True);time.sleep(5)
        if not verified:raise ValueError('Pages deployment not yet verified; stop before sending link as current data')
        result['pagesBuildVerified']=True
        result['verification']='GitHub Pages build commit and published index blob match local snapshot'
    (ROOT/'work/jst-live/publish-status.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    try:main()
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
