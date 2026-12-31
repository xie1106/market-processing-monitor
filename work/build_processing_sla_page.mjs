import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { attachIntervals } from './sla_stage_intervals.mjs';
import { gzipSync } from 'node:zlib';
const here=path.dirname(fileURLToPath(import.meta.url));
const outDir=path.resolve(here,'../outputs/2026-12-12-processing-sla');
const r=JSON.parse(await fs.readFile(path.join(here,'jst-live/fifo-report.json'),'utf8'));
if(!r.apiScanComplete)throw Error('API scan incomplete');
function qcEvents(b){let remaining=b.stages.qc.qty;return b.actualQcEvents.slice().sort((a,b)=>a.time.localeCompare(b.time)).flatMap(e=>{const qty=Math.min(Math.max(0,e.qty),remaining);remaining-=qty;return qty?[{time:e.time,qty,hours:(Date.parse(e.time.replace(' ','T')+'+08:00')-Date.parse(b.inbound.replace(' ','T')+'+08:00'))/3600000}]:[];});}
const data={asOf:r.asOf,queryStart:r.queryStart,method:r.method,marketConfirmed:!!r.marketScope.classificationComplete,
  openingBalanceCalibrated:r.openingBalanceCalibrated,batches:r.batches.filter(b=>b.qty>0).map(b=>({
    id:b.id,sku:b.sku,style:b.style,spec:b.spec,route:b.route,inbound:b.inbound,inboundDoc:b.inboundDoc,
    qty:b.qty,owner:b.owner,metrics:b.metrics,stages:b.stages,
    events:{qc:qcEvents(b),
      car:b.allocations.car.map(e=>({time:e.time,qty:e.qty,hours:e.hours})),shelf:b.allocations.shelf.map(e=>({time:e.time,qty:e.qty,hours:e.hours}))}
  }))};
const enrolment=JSON.parse(await fs.readFile(path.join(here,'jst-live/enrolment.json'),'utf8'));
attachIntervals(data.batches,enrolment.rows,r.unmatched);
// The view recalculates SLA metrics from shelving events; omit unused diagnostics and duplicate labels.
for(const b of data.batches){
 b.metrics={elapsedHours:b.metrics.elapsedHours};
 for(const k of ['qc','car','shelf']){const s=b.stages[k];b.stages[k]={qty:s.qty,hoursQty:s.hoursQty,avg:s.avg,finishedAt:s.finishedAt};}
 delete b.owner;
}
const template=await fs.readFile(path.join(here,'processing_sla_simple.html'),'utf8');
const script=await fs.readFile(path.join(here,'sla_help.js'),'utf8')+'\n'+await fs.readFile(path.join(here,'sla_mobile_view.js'),'utf8')+'\n'+await fs.readFile(path.join(here,'sla_tag_exceptions_view.js'),'utf8')+'\n'+await fs.readFile(path.join(here,'sla_simple_view.js'),'utf8');
// Keep the complete offline snapshot, while transferring repeated records once in gzip form.
const json=JSON.stringify(data),packed=gzipSync(Buffer.from(json),{level:9}).toString('base64');
const html=template.replace('__DATA__',()=>packed).replace('__VIEW__',()=>script);
await fs.mkdir(outDir,{recursive:true});
await fs.writeFile(path.join(outDir,'index.html'),html,'utf8');
const monthIntervals={};
for(const b of data.batches){const month=b.inbound.slice(0,7);monthIntervals[month]??={};for(const [key,s] of Object.entries(b.intervals)){const target=monthIntervals[month][key]??={qty:0,hoursQty:0,avg:null};target.qty+=s.qty;target.hoursQty+=s.hoursQty;target.avg=target.qty?target.hoursQty/target.qty:null;}}
await fs.writeFile(path.join(here,'jst-live/month-stage-intervals.json'),JSON.stringify({asOf:r.asOf,months:monthIntervals},null,2));
await fs.writeFile(path.join(here,'jst-live/tag-exceptions.json'),JSON.stringify({asOf:r.asOf,method:'同商品同货主FIFO推算；异常批次归属待核实',rows:data.batches.flatMap(b=>b.tagExceptions)},null,2));
await fs.writeFile(path.join(outDir,'使用说明.md'),`# 市场货加工时效监控系统\n\n数据截止：${r.asOf}（北京时间）。使用支持DecompressionStream的新版浏览器打开 index.html 即可使用，完整明细已压缩内嵌，支持离线查看。\n\n点击“超时未上架”卡片数量可查看对应未完成批次，并导出商品明细CSV；明细超时未上架件数合计与卡片一致，保留当前月份、流程和搜索条件。考核标准默认36小时，可在顶部修改为48小时或其他正数；按每次上架数量和耗时即时重算达标件数、达标率、超时及观察中数量，汇总、明细、悬浮说明和CSV导出同步使用当前标准。原始入库、退货、上架数量及环节耗时不会因标准变化而改变。页面顶部固定，表格内容在内部滚动，列标题和合计行保持可见。按入库月份统计，点击每日表日期查看当日各商品、入库批次及分次加工记录。明细表累计耗时从该批入库起算；未完成阶段显示已完成数量。顶部四项为所选入库月份全量商品的相邻环节平均耗时，不受流程和搜索筛选影响：入库→质检、吊牌→入库、质检→车标、车标→上架。每项按成功配对件数加权，缺少前后节点或顺序倒置的数量不计入，不当作零小时。质检→车标及车标→上架在同入库批次内按完成先后FIFO配对；吊牌→入库按同商品、同货主将先吊牌数量分配给之后入库批次，缺少期初数据暂不补造。卡片下方显示配对件数。净入库件数＝正数入库件数－已匹配负数入库的绝对件数－已匹配有效采购退货件数。例如负数入库为−1，扣减1件，每笔只扣一次。负数按同商品、仓库和货主冲减发生前最近入库批次，不限制采购单，不冲未来批次；尚未匹配的负数或归属未确认的采购退货暂不扣减。页面不显示退货明细。跨月完成计回原入库月份。\n\n36小时内上架达标，恰好36小时达标；超时已上架、超时未上架均不达标。暂算达标率＝入库到上架用时≤36小时的件数÷扣减后的净入库总件数。36小时内已上架的数量立即计入达标；未超36小时且未上架的剩余件数列为观察中，也计入净入库总件数和分母，但尚不判为超时。恰好36小时上架达标，恰好36小时尚未上架仍可观察，超过36小时尚未上架才不达标。逐次、逐件数判断，不按整批平均耗时判断。\n\n范围：商品编码命中质检或外采挂吊牌（不用质检）之一，允许动作晚于入库；排除已确认自有款和数字款号加W24/W25/S27的自有款。WM前缀保留候选，其余市场货身份仍待核准。\n\n车标、上架按同商品先入库先完成的FIFO原则推算，两节点独立分配。期初未完工库存暂缺，当前数据和达标率是管理暂算结果。现有暂存库存行创建时间不等于当前余量对应入库批次时间。已另设本机定时任务：北京时间周一至周日每天11:00开始更新，完成数量及网页发布校验后，向配置的钉钉群发送截至前一天23:59:59的日报并@所有人。群内仅发送一条精简日报：标题、真实数据截止时间、截止日所属月份累计36小时达标率、该月超时未上架数量与明细链接；每月1日发送上月最后一天截止的数据。本机需开机联网且Codex保持运行；当前网页仍为最近成功更新的数据快照。\n`,'utf8');
await fs.appendFile(path.join(outDir,'使用说明.md'),'\n吊牌顺序核查：标准为先吊牌后入库。点击顶部“吊牌→入库”的时间，查看所选整月的先入库后吊牌异常并导出CSV，不受流程和搜索筛选影响。正常平均值仅包含先吊牌后入库的推算配对；反向记录不计入正常平均值，不取绝对值，也不转配未来入库。配对限定同商品同货主，先前未配对入库优先消耗后续吊牌，已上架数量结束未配对入库；无本月入库归属的上架消耗此前吊牌，避免旧吊牌跨批次延用。异常明细显示入库单、两节点真实时间、异常件数、入库后至吊牌小时及日志ID。缺少直接单据关联和期初库存，异常批次归属仍为FIFO推算、待核实。此调整不改变入库至上架的36小时考核。\n');
console.log(JSON.stringify({file:path.join(outDir,'index.html'),asOf:data.asOf,batches:data.batches.length,bytes:Buffer.byteLength(html),rawDataBytes:Buffer.byteLength(json),compressedDataBytes:Buffer.from(packed,'base64').length}));
