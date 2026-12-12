"""Package the concise current dashboard, excluding old diagnostic deliverables."""
import json,zipfile
from pathlib import Path
root=Path(__file__).resolve().parent.parent
live=root/'work/jst-live'
out=root/'outputs/2026-12-12-processing-sla'
config=json.loads(Path('C:/Users/Administrator/Documents/Codex/2026-12-07/new-chat-3/.private/jst-config.json').read_text(encoding='utf8'))
def secrets(obj):
    if isinstance(obj,dict):
        for k,v in obj.items():
            if any(token in k.lower() for token in ('secret','token','app_key','appkey','webhook')) and isinstance(v,str) and len(v)>8:yield v
            else:yield from secrets(v)
    elif isinstance(obj,list):
        for v in obj:yield from secrets(v)
private=list(secrets(config))
ding_config=root/'.private/dingtalk-config.json'
if ding_config.exists():private.extend(secrets(json.loads(ding_config.read_text(encoding='utf-8-sig'))))
files=['index.html','使用说明.md']
for n in files:
    content=(out/n).read_text(encoding='utf8')
    if any(s in content for s in private):raise RuntimeError('Credential detected in package')
for name in ['市场货加工时效监控系统.zip','商品加工时效原型.zip']:
    with zipfile.ZipFile(root/'outputs'/name,'w',zipfile.ZIP_DEFLATED) as z:
        for n in files:z.write(out/n,n)
print(json.dumps({'status':'PASS','packagedFiles':files,'secretScan':'PASS','dataCutoff':json.loads((live/'fifo-report.json').read_text(encoding='utf8'))['asOf']},ensure_ascii=False))
