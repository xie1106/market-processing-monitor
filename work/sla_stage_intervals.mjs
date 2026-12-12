// Pair quantities in chronological order. Never subtract averages of different populations.
const time=t=>Date.parse(t.replace(' ','T')+'+08:00');
const empty=()=>({qty:0,hoursQty:0,avg:null});
function add(out,qty,start,end){const h=(time(end)-time(start))/3600000;if(qty<=0||h<0)throw Error('Invalid stage interval');out.qty+=qty;out.hoursQty+=qty*h;out.avg=out.hoursQty/out.qty;}
export function pairStages(previous,next){
  const out=empty(),queue=[],stream=[...previous.map((e,i)=>({...e,start:true,i})),...next.map((e,i)=>({...e,start:false,i}))].sort((a,b)=>time(a.time)-time(b.time)||Number(b.start)-Number(a.start)||a.i-b.i);
  for(const e of stream){if(e.qty<=0)continue;if(e.start){queue.push({time:e.time,qty:e.qty});continue;}let left=e.qty;for(const p of queue){const qty=Math.min(p.qty,left);if(qty>0){add(out,qty,p.time,e.time);p.qty-=qty;left-=qty;}if(left<=1e-7)break;}}
  return out;
}
export function attachIntervals(batches,enrolment){
  const owners=new Map(batches.map(b=>[b.id,String(b.owner)]));
  for(const b of batches)b.intervals={inboundQc:pairStages([{time:b.inbound,qty:b.qty}],b.events.qc),tagInbound:empty(),qcCar:pairStages(b.events.qc,b.events.car),carShelf:pairStages(b.events.car,b.events.shelf)};
  const eligible=new Set(batches.filter(b=>b.route!=='需质检').map(b=>b.sku));
  const queue=new Map(),stream=[...enrolment.filter(e=>e.type==='CustomerType_17'&&eligible.has(String(e.sku_id))).map(e=>({time:e.created,kind:'tag',sku:String(e.sku_id),owner:String(e.owner_co_id),qty:Number(e.qty),id:String(e.autoid)})),...batches.filter(b=>b.route!=='需质检').map(b=>({time:b.inbound,kind:'inbound',sku:b.sku,owner:owners.get(b.id),qty:b.qty,id:b.id,b}))].sort((a,b)=>time(a.time)-time(b.time)||(a.kind===b.kind?a.id.localeCompare(b.id):a.kind==='tag'?-1:1));
  for(const e of stream){const key=e.sku+'|'+e.owner;if(!queue.has(key))queue.set(key,[]);const q=queue.get(key);if(e.kind==='tag'){if(e.qty>0)q.push({time:e.time,qty:e.qty});else{let undo=-e.qty;for(let i=q.length-1;i>=0&&undo>1e-7;i--){const cut=Math.min(q[i].qty,undo);q[i].qty-=cut;undo-=cut;}}continue;}let left=e.qty;for(const p of q){const qty=Math.min(p.qty,left);if(qty>0){add(e.b.intervals.tagInbound,qty,p.time,e.time);p.qty-=qty;left-=qty;}if(left<=1e-7)break;}}
  return batches;
}
