/* Read-only operation inspection, driven by recorded job state. */
(() => {
 const root=document.querySelector('#run-flow');
 let selected='', snapshot, language='zh-CN', received=0, laneFilter='', statusFilter='', search='';
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 const t=(zh,en)=>language==='en'?en:zh;
 const lanes=[['collect','取材','Collect'],['understand','理解','Understand'],['select','准备素材','Prepare material'],['write','生成','Write'],['validate','保存前检查','Check before saving'],['publish','保存','Save']];
 const labels={'session-snapshot':['会话与素材快照','Session & source snapshot'],load:['读取公开素材','Load public sources'],search_keywords:['关键词检索','Keyword search'],search_connections:['定向搜索','Targeted search'],discover_open:['公开科技发现','Public tech discovery'],search_skills:['检索公开技能','Search public skills'],refresh_public:['更新公开素材','Refresh sources'],'web-search':['CLI 网页搜索','CLI web search'],'session-understanding':['更新兴趣与需求','Update interests and needs'],'session-understanding-bootstrap':['首批会话理解','First-batch session analysis'],'user-synthesis':['跨会话画像整合','Cross-session synthesis'],'profile':['更新兴趣与需求','Update interests and needs'],'material-quality':['筛选素材质量','Review source quality'],'editorial-review':['独立编辑质量审查','Independent editorial review'],'evidence-support':['事实依据核验','Verify source evidence'],'artifact-value':['产物价值审查','Review artifact value'],'publication-check':['保存检查','Publication checks'],'skill-refill':['生成候选','Write candidates'],'card-published':['卡片已保存','Card saved']};
 const rejectionLabels={duplicate_topic_stock:['同主题已达上限','Topic cap reached'],duplicate_concept:['概念重复','Duplicate concept'],unsupported_evidence:['依据不足','Unsupported evidence'],preference_conflict:['偏好排除','Excluded by preference'],source_language_mismatch:['语言不符','Language mismatch'],already_installed_skill:['技能已安装','Skill already installed'],skill_quota:['技能配额限制','Skill quota'],invalid_task:['任务格式不符','Invalid task'],editorial_review_invalid:['编辑审查未通过','Editorial review invalid'],unreviewed_editorial:['缺少编辑审查','Missing editorial review'],unreviewed_evidence:['缺少依据核验','Missing evidence check'],wrong_mode:['模式不匹配','Wrong mode'],wrong_type:['类型不匹配','Wrong type']};
 const formatRejections=obj=>{const entries=Object.entries(obj||{});if(!entries.length)return '';return entries.map(([k,n])=>(rejectionLabels[k]?t(...rejectionLabels[k]):k)+' ×'+n).join(' · ');};
 const failures={model_timeout:['模型调用超时','Model call timed out'],invalid_result:['结果校验失败','Result validation failed'],operation_failed:['操作失败；查看任务详情','Operation failed; inspect job details']};
 const states={queued:['排队中','Queued'],running:['运行中','Running'],completed:['已完成','Completed'],partial:['本轮已结束','Run ended'],failed:['失败','Failed'],cancelled:['已停止','Stopped']};
 function outcome(job,lang=language){
  const tr=(zh,en)=>lang==='en'?en:zh;
  const reasons={
   stock_filled:['已准备就绪','Ready','本次推荐准备已完成。','Recommendation preparation completed.'],
   interests_unchanged:['兴趣已检查','Interests checked','没有新的兴趣变化，保留现有推荐。','No new interest changes; existing recommendations are retained.'],
   interests_updated:['推荐已更新','Recommendations updated','已根据新兴趣更新推荐。','Recommendations have been updated for new interests.'],
   wave_limit:['本轮已结束','Run ended','本次已达到生成轮数上限，已有卡片可正常使用。','This run reached its wave limit. Existing cards remain available.'],
   budget_reached:['已达本次预算上限','Run budget reached','本次已达到单次任务的模型调用上限，已有卡片已完整保留。','This run reached its per-job model call limit. Existing cards are preserved.'],
   sample_empty:['本轮未继续产出','No further cards this run','本轮取样未继续产出，已暂停准备；这不表示所有素材都不合格。','This sample produced no further cards. Preparation paused; this does not mean all material failed quality review.'],
   stock_changed:['待继续准备','More preparation needed','执行期间推荐数量发生变化，已有卡片可正常使用。','Available recommendations changed during this run. Existing cards remain available.'],
   generation_error:['本次生成中断','Generation interrupted','生成遇到问题，已有卡片保留；稍后重试。','Generation encountered a problem. Existing cards are retained for a later retry.'],
   worker_interrupted:['后台任务中断','Worker interrupted','后台任务退出或超时，已有卡片保留；稍后重试。','The worker exited or timed out. Saved cards are retained for a later retry.']
  };
  const reason=reasons[job?.stopReason];
  let state=reason?tr(reason[0],reason[1]):tr(...(states[job?.status]||states.failed));
  let detail=reason?tr(reason[2],reason[3]):job?.error||'';
  if(!job?.stopReason&&['The preparation wave limit was reached before the stock target. Existing cards remain available.','已达到本次补货轮数上限，尚未补满目标库存；已有卡片可正常使用。','已达到本次准备轮数上限，尚未达到准备目标；已有卡片可正常使用。'].includes(detail))detail=tr('旧版记录未保存准确的停止原因；已有卡片可正常使用。','This historical record did not retain the exact stop reason. Existing cards remain available.');
  if(['No more worthwhile material matches this request.','没有更多符合本次条件且值得推荐的材料。'].includes(detail))detail=tr('这次取样没有继续产出推荐；旧版记录无法证明素材已耗尽。','This sample produced no further recommendations. This historical record does not establish exhausted supply.');
  if(job?.continuationId && ['queued','running'].includes(job.continuationStatus)){state=tr('已自动接续','Auto-continued');detail=tr('本轮已结束，下一轮准备已自动启动。','This run ended and its successor was automatically started.');}
  if(!['queued','running'].includes(job?.status) && job?.generated>0)state=tr(`新增 ${job.generated} 张 · `,`Added ${job.generated} · `)+state;
  return {state,detail};
 }
 const label=op=>labels[op.label]?t(...labels[op.label]):op.label.startsWith('card-')?t('写卡片','Write card')+' · '+op.label.replace('card-',''):op.label;
 function draw(force=false){
  if(!force&&root.contains(document.activeElement)&&document.activeElement.tagName==='INPUT')return;
  if(!snapshot)return;
  const logScroll=root.querySelector('.operation-table-wrap')?.scrollTop||0;
  const jobs=[...snapshot.active,...snapshot.history].filter(j=>j.kind==='refill');
  let job=jobs.find(j=>j.id===selected)||jobs[0];selected=job?.id||'';
  const active=job&&['queued','running'].includes(job.status);
  const fresh=Date.now()-received<15000&&(!active||!job.heartbeatAt||Date.now()/1000-job.heartbeatAt<30);
  root.className='run-flow'+(!fresh?' is-stale':'')+(active&&fresh?' is-live':'');
  const header=el('div',undefined,'flow-heading'),heading=el('div');
  heading.append(el('h2',t('生产进度','Production progress')));
  header.append(heading);
  if(jobs.length){const select=el('select');select.setAttribute('aria-label',t('选择生产任务','Select production run'));
   jobs.slice(0,100).forEach(j=>{const option=el('option',new Date(j.createdAt*1000).toLocaleTimeString(language==='en'?'en':'zh-CN')+' · '+outcome(j).state+' · '+(j.project?.split(/[\\/]/).filter(Boolean).pop()||t('全部','All')));option.value=j.id;option.selected=j.id===selected;select.append(option);});select.onchange=()=>{selected=select.value;draw();};header.append(select);}
  const operations=(job?.activity||[]).map(op=>op.label.startsWith('session-understanding')?{...op,lane:'understand'}:op);
  const runningOps=active&&fresh?operations.filter(op=>op.status==='running'):[];
  const summary=el('div',undefined,'flow-summary'+(job?.status==='completed'?' is-complete':''));
  const status=!job?t('尚未开始','Not started'):!fresh?t('等待状态更新','Waiting for status'):t(...(states[job.status]||states.failed));
  const liveInfo=el('div',undefined,'flow-live-info');
  liveInfo.append(el('span',status,'flow-state'+(active&&fresh?' live':'')));
  const working=lanes.filter(([key])=>runningOps.some(o=>o.lane===key));
  liveInfo.append(el('strong',!job?t('暂无生产任务','No production run yet'):working.length?working.map(([,zh,en])=>t(zh,en)).join(' ＋ '):job?.status==='queued'?t('任务已排队','Production is queued'):active?t('等待下一项操作','Waiting for the next operation'):outcome(job).state,'flow-now'));
  liveInfo.append(el('span',runningOps.length?t(`${runningOps.length} 项操作处理中，含等待返回`,`${runningOps.length} operations in flight, including provider waits`):t('当前没有执行中的操作','No operations currently running'),'flow-context'));
  summary.append(liveInfo);
  const meter=el('div',undefined,'flow-stock');
  meter.append(el('span',t('本次任务产出','This run output'),'flow-context'));
  const count=el('div',undefined,'flow-stock-number');count.append(el('strong',String(job?.generated??0)),el('span',t(' 张新增 · 轮次 ',' added · Wave ')+(job?.waves??'—')));meter.append(count);
  if(job?.available!==undefined||job?.target!==undefined)meter.append(el('span',t(`记录时待读 ${job?.available??'—'} / ${job?.target??'—'}`,`Ready at snapshot ${job?.available??'—'} / ${job?.target??'—'}`)+(job?.recoveryAttempts?' · '+t('重试 ','Retries ')+job.recoveryAttempts:''),'flow-context'));
  if(job?.heldForBalance>0)meter.append(el('span',job.sourcePolicyVersion>=2?t(`另有 ${job.heldForBalance} 条订阅推荐待后续展示`,`${job.heldForBalance} subscription recommendations saved for later`):t(`旧版任务记录：${job.heldForBalance} 条曾被配比暂缓`, `Historical run: ${job.heldForBalance} cards were held by the former quota`),'flow-context'));
  if(job?.supply)meter.append(el('span',t(`本次已取样 ${job.supply.tried||0} · 本批 ${job.supply.sampled||0}`,`Previously sampled this run ${job.supply.tried||0} · Current batch ${job.supply.sampled||0}`),'flow-context'));
  summary.append(meter);
  if(job&&!active&&outcome(job).detail){const reason=el('p',outcome(job).detail,'flow-stop-reason');reason.setAttribute('role','status');summary.append(reason);}
  const controls=el('div',undefined,'operation-filters');
  function filterSelect(name,value,options,onChange){const select=el('select');select.setAttribute('aria-label',name);for(const [key,title] of options){const option=el('option',title);option.value=key;option.selected=key===value;select.append(option);}select.onchange=()=>{onChange(select.value);draw();};const field=el('label',name);field.append(select);controls.append(field);}
  filterSelect(t('阶段','Stage'),laneFilter,[['',t('全部阶段','All stages')],...lanes.map(([key,zh,en])=>[key,t(zh,en)])],v=>laneFilter=v);
  filterSelect(t('状态','Status'),statusFilter,[['',t('全部状态','All statuses')],['running',t('运行中','Running')],['completed',t('已完成','Completed')],['failed',t('失败','Failed')]],v=>statusFilter=v);
  const form=el('form',undefined,'operation-search'),input=el('input');input.type='search';input.value=search;input.placeholder=t('搜索操作、标题或错误','Search operations, titles or errors');input.setAttribute('aria-label',input.placeholder);form.append(input,el('button',t('搜索','Search')));form.onsubmit=e=>{e.preventDefault();search=input.value.trim();draw(true);};controls.append(form);
  const rows=operations.filter(op=>(!laneFilter||op.lane===laneFilter)&&(!statusFilter||op.status===statusFilter)&&(!search||[label(op),op.title,op.error,JSON.stringify(op.rejections||{})].join(' ').toLowerCase().includes(search.toLowerCase()))).sort((a,b)=>(b.status==='running')-(a.status==='running')||(b.startedAt||0)-(a.startedAt||0));
  controls.append(el('span',t(`${rows.length} / ${operations.length} 条操作`,`${rows.length} / ${operations.length} operations`)));
  const wrap=el('div',undefined,'operation-table-wrap'),table=el('table',undefined,'data-table operation-table'),head=el('thead'),hr=el('tr');
  [t('阶段','Stage'),t('操作 / 标题','Operation / title'),t('状态','Status'),t('开始时间','Started'),t('耗时','Elapsed'),t('结果 / 错误','Result / error')].forEach(x=>hr.append(el('th',x)));head.append(hr);table.append(head);const body=el('tbody');
  for(const op of rows){const row=el('tr');const lane=lanes.find(x=>x[0]===op.lane);const mode=op.status==='running'?(!active?'interrupted':!fresh?'unknown':'running'):op.status;
   const statusText=mode==='interrupted'?t('未记录完成','No completion recorded'):mode==='unknown'?t('状态待确认','Unconfirmed'):t(...(states[mode]||states.failed));
   const seconds=Math.max(0,Math.round((op.finishedAt||(!active?job.finishedAt:undefined)||Date.now()/1000)-op.startedAt));const elapsed=el('td',seconds+'s');if(mode==='running')elapsed.dataset.start=op.startedAt;
   const result=[op.accepted!==undefined?t('通过 ','Accepted ')+op.accepted:'',op.error||op.reason||(failures[op.failureCode]?t(...failures[op.failureCode]):'')||(op.status==='failed'?t('未记录错误详情','No error details recorded'):''),formatRejections(op.rejections)].filter(Boolean).join(' · ')||'—';
   row.append(el('td',lane?t(lane[1],lane[2]):op.lane||'—'),el('td',op.title||label(op)),el('td',statusText,mode==='failed'?'operation-error':''),el('td',new Date(op.startedAt*1000).toLocaleTimeString(language==='en'?'en-GB':'zh-CN',{hour12:false})),elapsed,el('td',result));body.append(row);
  }
  table.append(body);wrap.append(table);if(!rows.length)wrap.append(el('p',t('没有匹配的操作记录','No matching operations')));
  root.replaceChildren(header,summary,controls,wrap);wrap.scrollTop=logScroll;

 }
 window.tideRunFlow={outcome,render(data,lang){snapshot=data;language=lang;received=Date.now();draw();},stale(){received=0;draw();}};
 // Freeze old running indicators even if the network request hangs.
 setInterval(()=>{
  if(received&&Date.now()-received>=15000){received=0;draw();}
  if(!document.hidden&&!root.classList.contains('is-stale'))root.querySelectorAll('.operation-table [data-start]').forEach(clock=>{clock.textContent=Math.max(0,Math.floor(Date.now()/1000-Number(clock.dataset.start)))+'s';});
 },1000);
})();
