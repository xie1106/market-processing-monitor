// Receipt and tagging queues share one chronological stream, separated by SKU and owner.
const ms=t=>Date.parse(t.replace(' ','T')+'+08:00');
export function pairTagReceipts(batches,enrolment,unmatchedShelf=[]){
 const eligible=batches.filter(b=>b.route!=='需质检'),skus=new Set(eligible.map(b=>b.sku));
 const tags=enrolment.filter(e=>e.type==='CustomerType_17'&&skus.has(String(e.sku_id))).map(e=>({id:String(e.autoid),time:e.created,sku:String(e.sku_id),owner:String(e.owner_co_id),qty:Number(e.qty)})).sort((a,b)=>a.time.localeCompare(b.time)||a.id.localeCompare(b.id));
 // Signed log corrections cancel the latest preceding quantities before matching.
 const positives=[];for(const e of tags){if(e.qty>=0){positives.push({...e});continue;}let undo=-e.qty;for(let i=positives.length-1;i>=0&&undo>0;i--){const p=positives[i];if(p.sku!==e.sku||p.owner!==e.owner)continue;const cut=Math.min(p.qty,undo);p.qty-=cut;undo-=cut;}}
 const state=new Map(),records=[],retired=[];
 const key=e=>e.sku+'|'+String(e.owner);
 const queue=e=>{const k=key(e);if(!state.has(k))state.set(k,{tags:[],receipts:[]});return state.get(k);};
 for(const b of batches){b.tagExceptions=[];b.intervals.tagInbound={qty:0,hoursQty:0,avg:null};}
 const stream=[...positives.filter(e=>e.qty>0).map(e=>({...e,kind:0})),...eligible.map(b=>({kind:1,time:b.inbound,sku:b.sku,owner:b.owner,id:b.id,b})),...eligible.flatMap(b=>b.events.shelf.map((e,i)=>({kind:2,time:e.time,sku:b.sku,owner:b.owner,id:b.id+'|'+i,b,qty:e.qty})))];
 // Opening/other-source shelves cannot be carried into future receipt cohorts.
 const owners=new Map();for(const b of eligible){if(!owners.has(b.sku))owners.set(b.sku,new Set());owners.get(b.sku).add(String(b.owner));}
 for(const e of unmatchedShelf.filter(e=>e.stage==='shelf'&&e.qty>0&&skus.has(e.sku))){const os=owners.get(e.sku);if(os.size===1)stream.push({kind:3,time:e.time,sku:e.sku,owner:[...os][0],qty:e.qty,id:e.eventId});}
 stream.sort((a,b)=>a.time.localeCompare(b.time)||a.kind-b.kind||a.id.localeCompare(b.id));
 function match(b,t,qty,abnormal){const hours=(ms(abnormal?t.time:b.inbound)-ms(abnormal?b.inbound:t.time))/3600000;const row={batchId:b.id,sku:b.sku,style:b.style,spec:b.spec,route:b.route,inboundDoc:b.inboundDoc,inbound:b.inbound,tagTime:t.time,tagLogId:t.id,qty,hours,method:'FIFO推算',status:abnormal?'先入库后吊牌':'正常'};records.push(row);if(abnormal)b.tagExceptions.push(row);else{const s=b.intervals.tagInbound;s.qty+=qty;s.hoursQty+=qty*hours;s.avg=s.hoursQty/s.qty;}}
 const received=new Map();
 for(const e of stream){const q=queue(e);
  if(e.kind===0){let left=e.qty;for(const p of q.receipts){const n=Math.min(left,p.left);if(n>0){match(p.b,e,n,true);p.left-=n;p.covered+=n;left-=n;}if(!left)break;}if(left)q.tags.push({...e,qty:left});}
  else if(e.kind===1){let left=e.b.qty;for(const t of q.tags){const n=Math.min(left,t.qty);if(n>0){match(e.b,t,n,false);t.qty-=n;left-=n;}if(!left)break;}const p={b:e.b,left,covered:e.b.qty-left,done:0};q.receipts.push(p);received.set(e.b.id,p);}
  else if(e.kind===2){const p=received.get(e.b.id);if(!p)continue;p.done+=e.qty;const keep=Math.max(0,p.b.qty-Math.max(p.done,p.covered));if(p.left>keep){retired.push({batchId:p.b.id,qty:p.left-keep,time:e.time,reason:'已上架但缺少前置吊牌记录'});p.left=keep;}}
  else {let left=e.qty;for(const t of q.tags){const n=Math.min(left,t.qty);if(n>0){t.qty-=n;left-=n;retired.push({tagLogId:t.id,qty:n,time:e.time,reason:'吊牌数量先被无本月入库归属的上架消耗'});}if(!left)break;}}
 }
 return {records,retired,exceptions:records.filter(r=>r.status==='先入库后吊牌')};
}
