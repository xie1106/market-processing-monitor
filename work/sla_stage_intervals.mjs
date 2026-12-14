// Pair quantities in chronological order. Never subtract averages of different populations.
import {pairTagReceipts} from './sla_tag_matching.mjs';
const time=t=>Date.parse(t.replace(' ','T')+'+08:00');
const empty=()=>({qty:0,hoursQty:0,avg:null});
function add(out,qty,start,end){const h=(time(end)-time(start))/3600000;if(qty<=0||h<0)throw Error('Invalid stage interval');out.qty+=qty;out.hoursQty+=qty*h;out.avg=out.hoursQty/out.qty;}
export function pairStages(previous,next){
  const out=empty(),queue=[],stream=[...previous.map((e,i)=>({...e,start:true,i})),...next.map((e,i)=>({...e,start:false,i}))].sort((a,b)=>time(a.time)-time(b.time)||Number(b.start)-Number(a.start)||a.i-b.i);
  for(const e of stream){if(e.qty<=0)continue;if(e.start){queue.push({time:e.time,qty:e.qty});continue;}let left=e.qty;for(const p of queue){const qty=Math.min(p.qty,left);if(qty>0){add(out,qty,p.time,e.time);p.qty-=qty;left-=qty;}if(left<=1e-7)break;}}
  return out;
}
export function attachIntervals(batches,enrolment,unmatchedShelf=[]){
  for(const b of batches)b.intervals={inboundQc:pairStages([{time:b.inbound,qty:b.qty}],b.events.qc),tagInbound:empty(),qcCar:pairStages(b.events.qc,b.events.car),carShelf:pairStages(b.events.car,b.events.shelf)};
  pairTagReceipts(batches,enrolment,unmatchedShelf);
  return batches;
}
