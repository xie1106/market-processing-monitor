'use strict';
const $=id=>document.getElementById(id), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number=v=>Number(v||0).toLocaleString('zh-CN',{maximumFractionDigits:2});
const duration=v=>v==null?'—':Number(v).toFixed(1)+' h';
const percent=(a,b)=>b?(100*a/b).toFixed(1)+'%':'—';
const stamp=t=>t?esc(t.slice(5,19)):'—';
let tab='daily';
let assessmentHours=36;
const slaText=value=>String(value).replace(/(^|[^\d.])36(H|小时|个)/g,(_,prefix,unit)=>prefix+assessmentHours+unit);
function recalculateAssessment(hours){
 assessmentHours=hours;
 for(const b of DATA.batches){const m=b.metrics,done=b.events.shelf.reduce((s,e)=>s+e.qty,0),good=b.events.shelf.reduce((s,e)=>s+(e.hours<=hours?e.qty:0),0),open=Math.max(0,b.qty-done),expired=m.elapsedHours>hours;
 Object.assign(m,{doneQty:done,good,allGood:good,lateDone:done-good,openQty:open,lateOpen:expired?open:0,observing:expired?0:open,due:expired?b.qty:0,evaluatedQty:done+(expired?open:0)});
 }
}
const months=[...new Set(DATA.batches.map(b=>b.inbound.slice(0,7)))].sort().reverse();
$('month').innerHTML=months.map(m=>`<option value="${esc(m)}">${esc(m.slice(0,4))}年${Number(m.slice(5))}月</option>`).join('');
$('month').value=months[0]||'';
const requestedMonth=new URLSearchParams(location.search||'').get('month');
if(months.includes(requestedMonth))$('month').value=requestedMonth;
$('updated').textContent='数据更新 '+DATA.asOf+'（北京时间）';
document.querySelectorAll('[data-help-label]').forEach(el=>{el.innerHTML=help(el.textContent,el.dataset.helpLabel);});
$('scopeNote').innerHTML=help('指定动作筛选','scope')+' · '+help('已扣减采购退货','net')+' · '+help(DATA.marketConfirmed?'市场货范围已核准':'市场货范围待核准','scope')+' · '+help(DATA.openingBalanceCalibrated?'期初已校准':'期初库存待校准','opening');
function filtered(){const query=$('search').value.trim().toUpperCase();return DATA.batches.filter(b=>b.inbound.startsWith($('month').value)&&($('route').value==='all'||b.route===$('route').value)&&(!query||b.sku.toUpperCase().includes(query)||b.style.toUpperCase().includes(query)));}
function aggregate(bs){const out={qty:0,doneQty:0,due:0,evaluatedQty:0,good:0,lateDone:0,lateOpen:0,observing:0,allGood:0,stages:{}};for(const b of bs){out.qty+=b.qty;for(const k of ['doneQty','due','evaluatedQty','good','lateDone','lateOpen','observing','allGood'])out[k]+=b.metrics[k]||0;}for(const k of ['qc','car','shelf']){const qty=bs.reduce((s,b)=>s+(b.stages[k].qty||0),0),hours=bs.reduce((s,b)=>s+(b.stages[k].hoursQty||0),0);out.stages[k]={qty,avg:qty?hours/qty:null};}return out;}
function groups(bs,key){const map=new Map();for(const b of bs){const value=key==='day'?b.inbound.slice(0,10):b.style;if(!map.has(value))map.set(value,[]);map.get(value).push(b);}return [...map].sort(([a],[b])=>a.localeCompare(b,'zh-CN',{numeric:true})).map(([key,batches])=>({key,batches,m:aggregate(batches)}));}
const summaryLabels=['净入库','已上架','36H内上架','超时已上架','超时未上架','观察中','36H达标率（暂算）','入库至质检','入库至车标','入库至上架'];
const summaryHelp=['net','done','good','lateDone','lateOpen','observing','rate','cumQc','cumCar','cumShelf'];
function metricCells(m){return `<td>${number(m.qty)}</td><td>${number(m.doneQty)}</td><td class="green">${number(m.good)}</td><td class="red">${number(m.lateDone)}</td><td class="red">${number(m.lateOpen)}</td><td>${number(m.observing)}</td><td>${percent(m.good,m.qty)}</td>`+['qc','car','shelf'].map(k=>`<td>${duration(m.stages[k].avg)}</td>`).join('');}
function monthlyIntervals(){const bs=DATA.batches.filter(b=>b.inbound.startsWith($('month').value)),out={};for(const k of ['inboundQc','tagInbound','qcCar','carShelf']){const qty=bs.reduce((s,b)=>s+b.intervals[k].qty,0),h=bs.reduce((s,b)=>s+b.intervals[k].hoursQty,0);out[k]={qty,avg:qty?h/qty:null};}return out;}
function renderOverview(bs){const m=aggregate(bs),intervals=monthlyIntervals();$('stageSummary').innerHTML=[['inboundQc','入库→质检'],['tagInbound','吊牌→入库'],['qcCar','质检→车标'],['carShelf','车标→上架']].map(([k,label])=>`<div class="stage"><div>${help(label,k)}</div><div class="value num">${intervals[k].avg==null?'—':intervals[k].avg.toFixed(1)}<span class="unit">小时</span></div><div class="muted">${help('全月按件加权','paired')} · ${k==='inboundQc'?'已匹配':'FIFO配对'} ${number(intervals[k].qty)} 件</div></div>`).join('');
 const cards=[['净入库件数',number(m.qty),''],['已上架件数',number(m.doneQty),''],[slaText('36H达标率（暂算）'),percent(m.good,m.qty),'rate'],['超时已上架',number(m.lateDone),'red'],['超时未上架',number(m.lateOpen),'red'],[slaText('未超36H待上架'),number(m.observing),'']];
 $('cards').innerHTML=cards.map(([label,value,cls],i)=>`<div class="card ${cls}"><div class="muted">${help(label,['net','done','rate','lateDone','lateOpen','observing'][i])}</div><div class="value num">${i===4?`<a class="metric-link" href="#overdue=all" aria-label="查看超时未上架 ${esc(value)} 件明细">${value}</a>`:value}</div></div>`).join('');
 $('summaryHead').innerHTML='<tr><th>'+(tab==='daily'?'入库日期':'款号')+'</th>'+summaryLabels.map((x,i)=>'<th>'+help(x,summaryHelp[i])+'</th>').join('')+'</tr>';
 $('summaryBody').innerHTML=groups(bs,tab==='daily'?'day':'style').map(g=>`<tr><td><a href="#${tab==='daily'?'day':'style'}=${encodeURIComponent(g.key)}">${esc(g.key)}</a></td>${metricCells(g.m)}</tr>`).join('')||'<tr><td colspan="11" class="empty">暂无符合条件的商品</td></tr>';
 $('summaryFoot').innerHTML=bs.length?`<tr><td>合计</td>${metricCells(m)}</tr>`:'';
 $('tableHelp').textContent=tab==='daily'?'点击入库日期，查看当天商品各环节耗时。':'点击款号，查看本月该款各入库批次耗时。';
 $('dailyTab').classList.toggle('active',tab==='daily');$('styleTab').classList.toggle('active',tab==='style');}
function stageCell(b,k){const s=b.stages[k],rows=b.events[k];if(k==='qc'&&b.route==='免质检'&&!s.qty)return '<td class="stage-cell"><span class="muted">无需质检</span></td>';if(!s.qty)return '<td class="stage-cell"><span class="muted">待'+({qc:'质检',car:'车标',shelf:'上架'}[k])+'</span></td>';const partial=s.qty<b.qty-1e-7,last=s.finishedAt||rows.map(e=>e.time).sort().at(-1);return `<td class="stage-cell"><div class="stage-hours num">${duration(s.avg)}</div><div class="stage-time">${partial?'最近完成':'全部完成'} ${stamp(last)}</div><div class="sub">${number(s.qty)} / ${number(b.qty)} 件${rows.length>1?' · 分次均耗时':' '}</div></td>`;}
function currentRoute(){const [key,raw]=location.hash.slice(1).split('=');if(!['day','style','overdue'].includes(key)||!raw||(key==='overdue'&&raw!=='all'))return null;try{return {key,value:decodeURIComponent(raw)};}catch{return null;}}
function details(bs,r){return bs.filter(b=>r.key==='overdue'?b.metrics.lateOpen>0:r.key==='day'?b.inbound.startsWith(r.value):b.style===r.value).sort((a,b)=>a.inbound.localeCompare(b.inbound)||a.sku.localeCompare(b.sku));}
function renderDetails(bs,r){const list=details(bs,r),m=aggregate(list),overdue=r.key==='overdue';$('detailTitle').textContent=overdue?'超时未上架明细':r.value+(r.key==='day'?' 入库商品明细':' 款商品明细');$('detailSubtitle').textContent=overdue?'仅显示入库已超过36小时且仍有待上架数量的批次；各节点耗时从入库起算。':'各节点耗时均从该批入库起算；分次完成按件数加权平均。';$('detailSummary').textContent=`${new Set(list.map(b=>b.sku)).size} 个商品 · ${list.length} 个入库批次 · `+(overdue?`超时未上架 ${number(m.lateOpen)} 件`:`净入库 ${number(m.qty)} 件 · 已上架 ${number(m.doneQty)} 件 · 36H达标率 ${percent(m.good,m.qty)}（暂算）`);
 const desktopList=window.matchMedia?.('(max-width: 700px)').matches?[]:list;
 $('detailBody').innerHTML=desktopList.map(b=>{const m=b.metrics;let status=m.lateOpen?'超时未完成':m.openQty?(m.due?'超时未完成':'加工中'):m.lateDone?'超时完成':'已完成';if(m.observing)status+=' · 观察中';const css=m.lateOpen||m.lateDone?'overdue':m.openQty?'':'done';return `<tr><td class="name"><strong>${esc(b.sku)}</strong><span class="sub">款号 ${esc(b.style)} · ${esc(b.spec||'')} · ${esc(b.route)}</span></td><td>${esc(b.inboundDoc)}<span class="sub">${esc(b.inbound.slice(0,19))}</span></td><td>${number(b.qty)}</td>${stageCell(b,'qc')}${stageCell(b,'car')}${stageCell(b,'shelf')}<td>${number(m.doneQty)}</td><td class="green">${number(m.allGood)}</td><td class="red">${number(m.lateDone)}</td><td class="red">${number(m.lateOpen)}</td><td class="status-cell"><span class="badge ${css}">${status}</span>${m.openQty?'<span class="sub">待上架 '+number(m.openQty)+' 件 · 已入库 '+duration(m.elapsedHours)+'</span>':''}</td><td><button class="row-toggle" data-batch="${esc(b.id)}">展开</button></td></tr>`;}).join('')||'<tr><td colspan="12" class="empty">暂无符合条件的商品</td></tr>';}
function render(){const bs=filtered(),r=currentRoute();$('overview').hidden=!!r;$('detail').hidden=!r;if(r)renderDetails(bs,r);else renderOverview(bs);
 if(r)renderMobileDetails(details(bs,r),r);else renderMobileSummary(bs);
 $('assessmentBadge').innerHTML=help('考核时效 '+assessmentHours+'H','assessment');
 $('rateNote').innerHTML=help(slaText('达标率＝36小时内上架件数÷净入库总件数'),'rate');
 $('detailWithin').innerHTML=help('36H内上架','within');
 if(r){$('detailSubtitle').textContent=slaText($('detailSubtitle').textContent);$('detailSummary').textContent=slaText($('detailSummary').textContent);}
}
function renderEvents(b){return '<div class="events-grid">'+[['qc','质检'],['car','车标'],['shelf','上架']].map(([k,label])=>`<section><h3>${label}记录 · 入库起算</h3>`+(b.events[k].length?b.events[k].map(e=>`<div class="event-line num">${esc(e.time.slice(0,19))}　${number(e.qty)} 件　${duration(e.hours)}</div>`).join(''):'<div class="event-line">'+(k==='qc'&&b.route==='免质检'?'无需质检':'暂无完成记录')+'</div>')+'</section>').join('')+'</div>';}
$('detailBody').addEventListener('click',event=>{const button=event.target.closest('button[data-batch]');if(!button)return;const row=button.closest('tr'),next=row.nextElementSibling;if(next&&next.classList.contains('events')){next.remove();button.textContent='展开';return;}const b=DATA.batches.find(b=>b.id===button.dataset.batch);if(!b)return;const expanded=document.createElement('tr');expanded.className='events';expanded.innerHTML='<td colspan="12">'+renderEvents(b)+'</td>';row.after(expanded);button.textContent='收起';});
function csv(rows){return '\uFEFF'+rows.map(row=>row.map(v=>'"'+String(v??'').replaceAll('"','""')+'"').join(',')).join('\r\n');}
function download(name,rows){const url=URL.createObjectURL(new Blob([csv(rows)],{type:'text/csv;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function summaryExport(){const rows=groups(filtered(),tab==='daily'?'day':'style').map(g=>{const m=g.m;return [g.key,m.qty,m.doneQty,m.good,m.lateDone,m.lateOpen,m.observing,percent(m.good,m.qty),...['qc','car','shelf'].map(k=>m.stages[k].avg?.toFixed(3)??'')];});return [[tab==='daily'?'入库日期':'款号',...summaryLabels.map(slaText)],...rows];}
function detailExport(){const r=currentRoute();if(!r)return [];const labels=['款号','商品编码','规格','流程','入库单','入库时间','净入库件数',...['质检','车标','上架'].flatMap(k=>['入库至'+k+'平均小时',k+'完成数量',k+'全部完成时间']),'已上架件数','36H内上架件数','超时已上架','超时未上架','待上架','36H达标率（暂算）','已入库小时','数据截止时间'];return [labels.map(slaText),...details(filtered(),r).map(b=>[b.style,b.sku,b.spec,b.route,b.inboundDoc,b.inbound,b.qty,...['qc','car','shelf'].flatMap(k=>[b.stages[k].avg?.toFixed(3)??'',b.stages[k].qty,b.stages[k].finishedAt||'']),b.metrics.doneQty,b.metrics.allGood,b.metrics.lateDone,b.metrics.lateOpen,b.metrics.openQty,percent(b.metrics.good,b.qty),b.metrics.elapsedHours.toFixed(3),DATA.asOf])];}
for(const id of ['month','route'])$(id).addEventListener('change',()=>{location.hash='';render();});$('search').addEventListener('input',render);
$('dailyTab').addEventListener('click',()=>{tab='daily';render();});$('styleTab').addEventListener('click',()=>{tab='style';render();});
$('exportSummary').addEventListener('click',()=>download('市场货加工时效_'+$('month').value+'_'+(tab==='daily'?'每日':'款式')+'_'+assessmentHours+'H.csv',summaryExport()));$('exportDetails').addEventListener('click',()=>download(currentRoute().key==='overdue'?'超时未上架明细_'+$('month').value+'_'+assessmentHours+'H.csv':'市场货商品明细_'+currentRoute().value+'_'+assessmentHours+'H.csv',detailExport()));
$('assessmentHours').value='36';
$('assessmentHours').addEventListener('input',()=>{const input=$('assessmentHours'),hours=Number(input.value);if(!input.value||!Number.isFinite(hours)||hours<=0||hours>8760){input.setAttribute('aria-invalid','true');return;}input.removeAttribute('aria-invalid');recalculateAssessment(hours);render();});
$('assessmentHours').addEventListener('change',()=>{if(!$('assessmentHours').value||!Number.isFinite(Number($('assessmentHours').value))||Number($('assessmentHours').value)<=0||Number($('assessmentHours').value)>8760){$('assessmentHours').value=String(assessmentHours);$('assessmentHours').removeAttribute('aria-invalid');}});
window.addEventListener('hashchange',render);setupHelp();setupMobile();recalculateAssessment(36);render();
