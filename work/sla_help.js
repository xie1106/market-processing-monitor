const HELP={
 fifo:'FIFO就是“先入库，先分配完成数量”。例如同一商品先入库100件、后入库80件，之后上架120件，先算前批100件完成，再算后批20件完成。车标、上架分别按此规则分配；这是数量推算，不能精确识别每一件实物。期初未完工库存尚待校准。',
 assessment:'从每批商品实际采购入库时间起，连续计算36个自然小时，包含夜间和节假日。上架用时≤36小时达标，超过36小时不达标；跨日、跨月不重新计时，完成结果归回原入库日期和月份。',
 month:'按采购入库月份归属商品批次。12月入库、1月才上架的商品，仍计入12月。顶部四项环节平均值统计所选整月，流程和搜索筛选仅影响下方数量、达标率及明细。',
 route:'需质检：命中质检动作；免质检：命中“外采挂吊牌（不用质检）”动作。同一商品同时命中两种动作时显示“流程待分批”，现有日志还不能把每次入库准确区分为两种流程。',
 updated:'当前页面是数据更新时点的快照。待上架时间和36小时状态均计算到该时点，页面不会自行从聚水潭持续刷新。',
 inboundQc:'所选入库月份内，入库到质检完成的平均时间。按各次完成件数加权：耗时×件数之和÷匹配件数。只计算已匹配质检完成记录的数量，未质检和免质检数量不按0小时计入。',
 tagInbound:'标准流程是先吊牌后入库。按同商品、同货主FIFO数量推算，正常配对按件加权。先入库后吊牌列为异常，不计入此平均值，也不再转配未来入库。已上架数量会结束未配对入库或消耗无本月归属的前置吊牌；缺失期初数据仍会影响关联。点击时间查看本月异常并导出；异常批次归属为推算、待核实，不影响入库到上架考核。',
 qcCar:'所选入库月份内，从质检完成到车标完成的平均时间。在同一推算入库批次中，将质检与之后的车标数量按先后顺序配对，再按配对件数加权；免质检或缺少前后记录的数量不计入。',
 carShelf:'所选入库月份内，从车标完成到上架完成的平均时间。在同一推算入库批次中，将车标与之后的上架数量按先后顺序配对，再按配对件数加权。缺少前后记录或时间顺序相反的数量不计入。',
 paired:'配对件数是同时有该环节起点和终点、且能按数量匹配的件数。各环节覆盖数量不同，因此平均值不能直接相加或相减。分次完成按件数加权，缺少记录不按0小时处理。',
 net:'净入库件数＝正数入库件数－已匹配负数入库的绝对件数－已匹配有效采购退货件数。例如负数入库为−1，扣减1件，每笔只扣一次。负数按同商品、仓库和货主，冲减发生前最近入库批次，不限制采购单，不冲未来批次；尚未匹配的负数或归属未确认的采购退货暂不扣减。',
 done:'截至数据更新时点，已分配到这些入库批次的上架件数，包含36小时内上架和超时上架。车标、上架依据同商品FIFO数量推算。',
 due:'已判定件数＝36小时内上架＋超时已上架＋超时未上架。它只表示已有明确结果的数量；达标率的分母始终是净入库总件数。',
 good:'从该批实际入库到本次上架用时≤36小时的件数，立即计入达标率分子；不需要等到整批入库满36小时。每次分次上架分别按数量判断。',
 rate:'36小时达标率＝入库到上架用时≤36小时的件数÷净入库总件数。分母已扣除已匹配负数入库的绝对件数和有效采购退货件数。未满36小时且未上架的数量也计入分母，但仍标记为观察中，尚不判为超时。各批分次上架逐次按件数判断，月度按达标总件数÷净入库总件数，不平均各日或各款的百分比。市场货范围、期初库存待核准，当前为FIFO暂算。',
 lateDone:'已完成上架，但从该批实际入库到这次上架超过36小时的件数，计为不达标。',
 lateOpen:'截至数据更新时点，入库已超过36小时、仍未上架的件数，计为不达标。只计算未上架的剩余数量。',
 observing:'截至数据更新时点，入库尚未超过36小时且仍未上架的剩余件数。它们计入净入库总件数及达标率分母，暂未计入达标分子，但尚不判为超时。后续在36小时内上架就计为达标；超过36小时仍未上架才转为超时。',
 cumQc:'本表为从该批采购入库到质检完成的累计耗时，按已完成件数加权。它与顶部相邻环节指标的统计范围不同。',
 cumCar:'本表为从该批采购入库到车标完成的累计耗时，按已完成件数加权，车标数量按FIFO推算；顶部“质检→车标”只计算两个相邻节点之间的时间。',
 cumShelf:'本表为从该批采购入库到上架完成的累计耗时，按已上架件数加权，数量按FIFO推算。36小时考核按各次上架实际耗时逐次判断，不按这一平均值判定。',
 coverage:'“已完成数量 / 净入库数量”。部分完成时显示最近一次完成时间；全部完成时显示最后一件的完成时间。平均耗时只按已完成部分计算。',
 within:'这批商品中，在入库后≤36小时完成上架的全部件数，立即计为达标；与每日表“36H内上架”使用相同口径。',
 batch:'同一商品的每张采购入库单单独作为一批，分别从本次入库时间开始计时。相同商品多次入库时，车标和上架数量优先分配给较早入库的批次。',
 status:'按这批商品当前是否还有未上架余量，以及是否超过36小时显示状态。分批上架可能同时有达标、超时完成和未完成件数，以各数量列为准。',
 records:'展开查看这个入库批次中，质检、车标、上架的每次完成时间、件数和从入库起算的耗时。车标及上架记录已经按FIFO分配到该批次。',
 scope:'只纳入操作日志出现“质检”或“外采挂吊牌（不用质检）”任一动作的商品编码；动作允许发生在入库之后。已排除确认自有款和数字款号加W24/W25/S27的自有款，WM前缀保留为候选。其余商品的市场货身份仍待核准。',
 opening:'本月1日零点之前尚未完成的库存明细暂缺。早期加工日志可能涉及期初商品，会影响FIFO分配到本月批次的准确性，因此当前结果标记为推算，未将缺失期初库存认定为0。'
};
function help(label,key){return `<span class="help-anchor" tabindex="0" role="button" data-help="${esc(key)}" aria-label="${esc(slaText(label))}，查看说明">${esc(slaText(label))}<span class="help-icon" aria-hidden="true">ⓘ</span></span>`;}
function setupHelp(){
 const tip=$('metricTooltip');let active=null;
 function hide(){if(active)active.removeAttribute('aria-describedby');active=null;tip.hidden=true;}
 function show(anchor){const text=HELP[anchor.dataset.help];if(!text)return;hide();active=anchor;tip.textContent=slaText(text);tip.hidden=false;anchor.setAttribute('aria-describedby','metricTooltip');const rect=anchor.getBoundingClientRect(),width=Math.min(340,window.innerWidth-24);tip.style.width=width+'px';tip.style.left=Math.max(12,Math.min(rect.left,window.innerWidth-width-12))+'px';const height=tip.getBoundingClientRect().height;tip.style.top=Math.max(12,rect.bottom+8+height<=window.innerHeight-12?rect.bottom+8:rect.top-height-8)+'px';}
 const target=event=>event.target.closest?.('[data-help]');
 document.addEventListener('mouseover',event=>{const anchor=target(event);if(anchor&&anchor!==active)show(anchor);});
 document.addEventListener('mouseout',event=>{const anchor=target(event);if(anchor&&!anchor.contains(event.relatedTarget))hide();});
 document.addEventListener('focusin',event=>{const anchor=target(event);if(anchor)show(anchor);});
 document.addEventListener('focusout',hide);
 document.addEventListener('click',event=>{const anchor=target(event);if(anchor)show(anchor);else hide();});
 document.addEventListener('keydown',event=>{if(event.key==='Escape'){hide();return;}const anchor=target(event);if(anchor&&['Enter',' '].includes(event.key)){event.preventDefault();show(anchor);}});
 document.addEventListener('scroll',hide,true);document.addEventListener('input',hide);document.addEventListener('change',hide);window.addEventListener('resize',hide);window.addEventListener('hashchange',hide);
}
