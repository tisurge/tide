const inspirationState={loading:true,error:'',job:{status:'idle'},model:'',generatedAt:'',sourceCount:0,direction:'全部方向'};
let initialDeliveryPending=false;
let inspirationPoll=null, currentHandoff=null, openingTopicId=null;
let inspirationPayload='',inspirationTopicsPayload='',inspirationStreaming=false;
const directions=['全部方向','继续深挖','连接新发现'];
const directionLabels={'继续深挖':'继续深挖','连接新发现':'兴趣延伸','跨话题连接':'兴趣延伸','自由探索':'延伸阅读'};
function inspirationLabel(direction){
 const en=window.tideI18n?.language==='en';
 if(en){const enMap={'继续深挖':'Deep Dive','连接新发现':'Related','跨话题连接':'Related','自由探索':'Reading'};return enMap[direction]||direction||'Discover';}
 return directionLabels[direction]||direction||'精选推荐';
}
const directionStyles={'继续深挖':'dig','跨话题连接':'connect','反向思考':'rethink','动手验证':'build','连接新发现':'connect','自由探索':'explore'};
const PAPER_HOSTS=['arxiv.org','alphaxiv.org','openreview.net','semanticscholar.org','aclanthology.org','aclweb.org','papers.nips.cc','dl.acm.org','ieeexplore.ieee.org','nature.com','science.org','biorxiv.org','medrxiv.org','jmlr.org','pnas.org','neurips.cc','icml.cc','iclr.cc','openaccess.thecvf.com','doi.org'];
const REPO_HOSTS=['github.com','gitlab.com','codeberg.org'];
const DISCUSSION_HOSTS=['news.ycombinator.com','reddit.com','old.reddit.com','new.reddit.com','np.reddit.com','lobste.rs','stackoverflow.com','stackexchange.com','v2ex.com','linux.do'];
const PRODUCT_HOSTS=['openai.com','anthropic.com','claude.ai','deepmind.google','ai.meta.com','mistral.ai','x.ai','cursor.com','vercel.com','producthunt.com','qwenlm.github.io'];
const HF_NON_REPO=new Set(['papers','blog','posts','docs','learn','tasks','collections','datasets']);
function isTaskLikeCard(t){return Boolean(t&&(t.task||t.todo||t.cardKind==='task'||t.cardKind==='artifact'));}
function isPureSubscriptionCard(t){
 const acq=Array.isArray(t?.acquisition)?t.acquisition:[];
 if(acq.length===1&&acq[0]==='subscription')return true;
 const refs=t?.externalReferences||[];
 if(!refs.length)return false;
 let sawFeed=false;
 for(const ref of refs){
  const methods=Array.isArray(ref?.discoveryMethods)?ref.discoveryMethods:[];
  if(methods.some(m=>m&&m!=='subscription'))return false;
  if(ref?.feedId||String(ref?.evidenceType||'').startsWith('feed-')||methods.includes('subscription'))sawFeed=true;
 }
 return sawFeed;
}
function contentFormLabel(t){
 if(!t||isTaskLikeCard(t))return '';
 const en=window.tideI18n?.language==='en';
 if(t.isSkillRecommendation||t.skillMeta?.installCommand)return en?'Agent Skill':'实用技能';
 const map={paper:['论文研究','Research'],repo:['开源项目','Open Source'],product:['前沿产品','AI Launch'],discussion:['社区讨论','Discussion'],engineering:['工程实践','Engineering'],explanation:['深度解析','Deep Dive'],subscription:['精选订阅','Curated'],discovery:['延伸阅读','Reading'],reading:['延伸阅读','Reading']};
 if(t.contentForm&&map[t.contentForm])return map[t.contentForm][en?1:0];
 let productHost=false;
 for(const ref of t.externalReferences||[]){
  if(!ref?.url)continue;
  let u;try{u=new URL(ref.url);}catch{continue;}
  const host=u.hostname.toLowerCase().replace(/^www\./,'');
  const segs=u.pathname.toLowerCase().split('/').filter(Boolean);
  if(host==='skills.sh')return en?'Agent Skill':'实用技能';
  if(u.pathname.toLowerCase().endsWith('.pdf'))return en?'Research':'论文研究';
  if(PAPER_HOSTS.some(ph=>host===ph||host.endsWith('.'+ph)))return en?'Research':'论文研究';
  if(host==='huggingface.co'&&segs[0]==='papers')return en?'Research':'论文研究';
  if(REPO_HOSTS.includes(host)&&segs.length>=2&&!['orgs','topics','trending','explore','blog'].includes(segs[0])){
   if(segs.length>=3&&['issues','pull','pulls','discussions'].includes(segs[2]))return en?'Discussion':'社区讨论';
   return en?'Open Source':'开源项目';
  }
  if(host==='huggingface.co'&&segs.length>=2&&!HF_NON_REPO.has(segs[0]))return en?'Open Source':'开源项目';
  if(DISCUSSION_HOSTS.some(dh=>host===dh||host.endsWith('.'+dh)))return en?'Discussion':'社区讨论';
  if(PRODUCT_HOSTS.some(ph=>host===ph||host.endsWith('.'+ph))||(host==='huggingface.co'&&['blog','posts'].includes(segs[0])))productHost=true;
 }
 const basis=t.editorialReview?.valueBasis||'';
 if(basis==='industrial_lesson')return en?'Engineering':'工程实践';
 if(basis==='explanation')return en?'Deep Dive':'深度解析';
 if(productHost)return en?'AI Launch':'前沿产品';
 if(isPureSubscriptionCard(t))return en?'Curated':'精选订阅';
 return en?'Reading':'延伸阅读';
}
// Line glyphs share a 24px grid; strokes stay the same pixel width at every size.
const directionGlyphs={
 dig:'<path d="M2.4 13.2A9.6 9.6 0 0 1 21.6 13.2A7.2 7.2 0 0 1 7.2 13.2A4.8 4.8 0 0 1 16.8 13.2A2.4 2.4 0 0 1 12 13.2"/>',
 connect:'<path d="M10.85 17.71A6 6 0 1 1 13.02 16.46"/><path d="M13.15 6.29A6 6 0 1 1 10.98 7.54"/>',
 explore:'<path d="M12 1.5Q12.75 11.25 19 12Q12.75 12.75 12 22.5Q11.25 12.75 5 12Q11.25 11.25 12 1.5Z"/>'
};
function directionGlyph(style){return `<svg class="direction-glyph" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${directionGlyphs[style]||directionGlyphs.explore}</svg>`;}
function directionPill(direction,style){return `<span class="type-pill">${directionGlyph(style)}<span>${E(inspirationLabel(direction))}</span></span>`;}
function contentFormPill(t){const label=contentFormLabel(t);return label&&label!==inspirationLabel(t.direction)?`<span class="type-pill form-pill"><span>${E(label)}</span></span>`:'';}
function inspirationPanel(){
 const en=window.tideI18n?.language==='en';
 const running=inspirationState.job.status==='running',cfg=window.tideSetup?.settings;
 const count=visibleItems().length;
 const meta=inspirationState.meta||{};
 const queue=inspirationState.queue||{pending:0,batch:0,cards:0,limit:4};
 const queueText=running&&(queue.batch>1||queue.pending)?(en?`Batch ${queue.batch}${queue.pending?`, ${queue.pending} queued`:''}. `: `第 ${queue.batch} 批${queue.pending?`，还有 ${queue.pending} 批排队`:''}${queue.batch>1?`，前面已生成 ${queue.cards} 张`:''}。`):'';
 const batchSize=cfg?.defaults?.count||5;
 const generateLabel=count?(en?`✧ Next batch · ${batchSize}`:`✧ 看下一组 · ${batchSize} 张`):(en?'Discover':'开始发现');
 const available=inspirationState.available||0;
 const notice=(available&&!count?(en?`${available} recommendations are ready to view.`:`已有 ${available} 张推荐准备好，可直接查看。`):'')||(count?(en?`${count} topics ready to explore`:`共 ${count} 个可聊的话题`):'')||inspirationState.error||(['error','partial'].includes(inspirationState.job.status)?inspirationState.job.message:'')||(running?queueText+inspirationState.job.message:(en?'No recommendations yet':'暂无推荐'));
 return `<div><p class="${!count&&!available&&(inspirationState.error||['error','partial'].includes(inspirationState.job.status))?'session-error':''}" role="status">${E(notice)}</p></div><div class="inspiration-panel-actions">${running&&queue.pending?`<button class="text-button" data-inspiration-action="clear-queue">${en?'Clear queue':'取消排队'}</button>`:''}<button class="primary-button" data-inspiration-action="generate" ${!cfg||deliveryBusy?'disabled':''}>${deliveryBusy?(en?'Loading…':'正在读取…'):generateLabel}</button></div>`;
}

// Zero-LLM Interest Mixer over persisted user_understanding and recommendationPreferences.
const MIXER_COLLAPSED_KEY='tide-mixer-collapsed';
let mixerBusy=false;
function renderInterestMixer(){
 const root=$('#interest-mixer');
 if(!root)return;
 if(view!=='discover'||Boolean(query)||!window.tideSetup?.ready){root.hidden=true;return;}
 const mixer=window.tideSetup.interestMixer||{items:[],preferences:{prefer:[],less:[],exclude:[]}};
 const items=mixer.items||[];
 const en=window.tideI18n?.language==='en';
 const tunedCount=items.filter(x=>x.state&&x.state!=='neutral').length;
 const extractedCount=items.filter(x=>x.extracted).length;
 const storedCollapsed=readStorage(MIXER_COLLAPSED_KEY,null);
 const open=storedCollapsed===null?items.length>0:!storedCollapsed;
 root.hidden=false;
 const summaryMeta=items.length
  ?(en?`${extractedCount} from sessions${tunedCount?` · ${tunedCount} tuned`:''}`:`提炼 ${extractedCount} 个方向${tunedCount?` · 已调 ${tunedCount} 项`:''}`)
  :(en?'Appears automatically once local sessions are analyzed':'会话理解完成后自动提炼主要兴趣方向');
 const chips=items.length
  ?`<div class="mixer-tags">${items.map(item=>`<div class="mixer-chip is-${E(item.state||'neutral')}"><span class="mixer-subject" data-user-content>${E(item.text)}</span>${item.supportCount>=2?`<small class="mixer-support" title="${en?`Observed across ${item.supportCount} sessions`:`出现在 ${item.supportCount} 段会话中`}">×${item.supportCount}</small>`:''}<span class="mixer-actions" role="group" aria-label="${E(item.text)}">${[['prefer',en?'More':'多推'],['less',en?'Less':'少推'],['exclude',en?'Mute':'屏蔽']].map(([eff,label])=>`<button type="button" class="mixer-btn ${eff} ${item.state===eff?'is-on':''}" data-mixer-text="${E(item.text)}" data-mixer-effect="${eff}" aria-pressed="${item.state===eff}" ${mixerBusy?'disabled':''}>${label}</button>`).join('')}</span></div>`).join('')}</div>`
  :`<p class="mixer-empty">${en?'No extracted session tags yet. You can also configure persistent preferences in the ':'当前还没有已提炼的会话方向标签，也可以前往'}<a href="/dashboard#settings-pane">${en?'Dashboard':'控制面板'}</a>${en?'.':'手动管理推荐偏好。'}</p>`;
 const html=`<details class="mixer-details" ${open?'open':''}><summary class="mixer-summary"><span class="mixer-title"><span>◈</span><strong>${en?'Interest Mixer':'兴趣调音台'}</strong><small>${E(summaryMeta)}</small></span><span class="mixer-hint">${en?'One-click tune · zero model calls':'一键多推 / 少推 / 屏蔽 · 零模型调用'}</span></summary><div class="mixer-body">${chips}</div></details>`;
 if(renderedMarkup.get(root)!==html){
  root.innerHTML=html;renderedMarkup.set(root,html);
  root.querySelector('.mixer-details')?.addEventListener('toggle',e=>{
   try{localStorage.setItem(MIXER_COLLAPSED_KEY,JSON.stringify(!e.currentTarget.open));}catch{}
  });
 }
}
async function toggleInterestPreference(text,effect){
 if(!text||mixerBusy)return;
 const mixer=window.tideSetup?.interestMixer;
 const existing=mixer?.items?.find(x=>x.text.toLowerCase()===text.toLowerCase());
 const nextEffect=existing?.state===effect?'neutral':effect;
 mixerBusy=true;renderInterestMixer();
 try{
  const result=await sessionRequest('/api/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text,effect:nextEffect})});
  window.tideSetup.settings=result.settings;
  window.tideSetup.interestMixer=result.interestMixer;
  order=defaultOrder();
  mixerBusy=false;
  render();
  await loadInspirations();
  const en=window.tideI18n?.language==='en';
  const labels={prefer:en?'Set to recommend more':'已设为多推',less:en?'Set to recommend less':'已设为少推',exclude:en?'Muted from recommendations':'已屏蔽该方向',neutral:en?'Preference cleared':'已恢复默认权重'};
  toast(labels[nextEffect]||labels.neutral);
 }catch(error){
  mixerBusy=false;renderInterestMixer();
  toast((window.tideI18n?.language==='en'?'Could not save preference: ':'偏好未保存：')+error.message);
 }
}

let deliveryBusy=false;
let pendingDeliveryId=null;
function clearPendingDelivery(){
 pendingDeliveryId=null;
 try{sessionStorage.removeItem('tide-pending-delivery');}catch{}
}
let inspirationRevision=-1,inspirationInstance=null;
function applyInspirationState(data){
 const reset=data.cacheResets?.recommendations;
 if(reset&&readStorage('tide-recommendation-reset',null)!==reset){
  saved.clear();stackIds.clear();landingIds.clear();knownInspirationIds=null;
  try{for(const key of ['tide-saved','tide-inspiration-stack-v1','zhigeng-saved','zhigeng-inspiration-stack-v1'])localStorage.removeItem(key);}catch{}
  persist('tide-recommendation-reset',reset);
 }

 if(data.instance===inspirationInstance&&data.revision<inspirationRevision)return;
 inspirationInstance=data.instance;inspirationRevision=data.revision??-1;
 clearTimeout(inspirationPoll);
 inspirationPoll=setTimeout(loadInspirations,!inspirationStreaming&&data.job.status==='running'?2500:30000);
 const payload=JSON.stringify(data);
 if(payload===inspirationPayload&&!inspirationState.error&&JSON.stringify(inspirationState.job)===JSON.stringify(data.job))return;
 inspirationPayload=payload;
 const topicPayload=JSON.stringify(data.topics);
 if(topicPayload!==inspirationTopicsPayload){
  inspirationTopicsPayload=topicPayload;
  for(let i=topics.length-1;i>=0;i--)if(topics[i].generated)topics.splice(i,1);
  // Newest batch first; within each streamed batch, latest completed card first.
  const newestFirst=[...data.topics].sort((a,b)=>(Date.parse(b.createdAt)||0)-(Date.parse(a.createdAt)||0));
  const groups=new Map();newestFirst.forEach(t=>{const key=Date.parse(t.createdAt)||0;if(!groups.has(key))groups.set(key,[]);groups.get(key).push(t);});
  const arranged=[];for(const group of groups.values()){
   if(group.every(t=>Number.isInteger(t.batchIndex))){arranged.push(...group.sort((a,b)=>b.batchIndex-a.batchIndex));continue;}
   const pending=[...group];while(pending.length){const before=pending.length;for(const kind of directions.slice(1)){const i=pending.findIndex(t=>t.direction===kind);if(i>=0)arranged.push(pending.splice(i,1)[0]);}if(pending.length===before){arranged.push(...pending);break;}}
  }
  arranged.forEach(t=>topics.push({...t,generated:true,cardKind:t.kind,kind:'idea',source:'Tide',cat:t.category,desc:t.hook,body:t.hook,reason:t.why,links:(t.references||[]).map(r=>r.session_id)}));
  order=defaultOrder();
  data.topics.forEach(t=>{if(t.feedback==='saved'||t.feedback==='liked')saved.add(t.id);else saved.delete(t.id);});
  collectStackArrivals(data);
 }
 Object.assign(inspirationState,{loading:false,error:'',job:data.job,model:data.model,generatedAt:data.generatedAt,sourceCount:data.sourceCount,meta:data.meta||{},budget:data.budget,queue:data.queue,available:data.available||0});
 saveStackMemory();
 renderInspirations();
 // Deliver the first ready batch through the same idempotent POST as the button.
 // Polling GETs remain read-only, and later batches still require a user action.
 if(window.tideSetup?.ready&&!data.topics.length&&data.available>=(window.tideSetup.settings?.defaults?.count||5)&&!initialDeliveryPending){initialDeliveryPending=true;generateInspirations().finally(()=>{initialDeliveryPending=false;});}
}
let loadInspirationsInFlight=null;
async function loadInspirations(){
 if(loadInspirationsInFlight)return loadInspirationsInFlight;
 loadInspirationsInFlight=(async()=>{
  try{applyInspirationState(await sessionRequest('/api/inspirations'));}
  catch(error){inspirationState.loading=false;inspirationState.error=(window.tideI18n?.language==='en'?'Recommendations unavailable: ':'灵感服务暂时不可用。')+error.message;render();}
  finally{loadInspirationsInFlight=null;}
 })();
 return loadInspirationsInFlight;
}
async function generateInspirations(){
 if(!window.tideSetup?.ready||deliveryBusy)return;
 deliveryBusy=true;renderInspirationChrome();
 // Keep an uncertain request ID until its response arrives; retry never consumes twice.
 try{
  if(!pendingDeliveryId){
   try{pendingDeliveryId=sessionStorage.getItem('tide-pending-delivery');}catch{}
   if(!pendingDeliveryId){
    pendingDeliveryId=crypto.randomUUID();
    try{sessionStorage.setItem('tide-pending-delivery',pendingDeliveryId);}catch{}
   }
  }
  const result=await sessionRequest('/api/feed/recommend',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request:{},requestId:pendingDeliveryId,channel:'web'})});
  clearPendingDelivery();
  try{sessionStorage.setItem('tide-last-delivery',result.requestId);}catch{}
  await loadInspirations();
  const en=window.tideI18n?.language==='en';
  if(result.cards.length)toast(en?`Opened ${result.cards.length} recommendations`:`已展开 ${result.cards.length} 条推荐`);
  else {
   const running=['queued','running'];
   const active=[result.refill,result.todoRefresh].some(job=>running.includes(job?.status));
   const stopped=[result.refill,result.todoRefresh].find(job=>['failed','partial'].includes(job?.status));
   toast(active?(en?'No matching cards yet — preparing in the background.':'暂时没有符合条件的卡片，后台正在准备。'):stopped?
    (en?'No matching cards yet. '+(stopped.error||'Preparation finished without publishing cards.'):'暂时没有符合条件的卡片。'+(stopped.error||'本次准备已结束，尚未完成。')):
    (en?'No matching cards yet; background preparation was not started.':'暂时没有符合条件的卡片，本次未启动后台准备。'));
  }
 }catch(error){
  if(error.code==='receipt_conflict')clearPendingDelivery();
  toast((window.tideI18n?.language==='en'?'Could not load recommendations; retry: ':'读取推荐未完成，可重试：')+error.message);
 }
 finally{deliveryBusy=false;renderInspirationChrome();}
}

// New cards collect in a stack in the first grid slot so the grid never moves while a batch streams in.
const STACK_KEY='tide-inspiration-stack-v1',STACK_LAYERS=6,STACK_SLOT_ID='__inspiration-stack';
const stackIds=new Set(),landingIds=new Set(),reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
let knownInspirationIds=null,currentInspirationIds=[],stackSlotRendered=false;
function isInspirationStacked(id){return stackIds.has(id);}
function stackedTopics(){return order.filter(t=>t.generated&&stackIds.has(t.id));}
function stackSlotWanted(){return view==='discover'&&!query&&(stackIds.size>0||(inspirationState.job.status==='running'&&!currentInspirationIds.length));}
function discoverFeedIds(){
 const current=[view,query];view='discover';query='';
 try{return new Set(visibleItems(true).map(t=>t.id));}finally{[view,query]=current;}
}
function collectStackArrivals(data){
 currentInspirationIds=data.topics.map(t=>t.id);
 const first=!knownInspirationIds;
 const firstBatch=first||knownInspirationIds.size===0;
 if(first){
  // Restore pending cards only for the same generation. Old browser state is not evidence of new delivery.
  const memory=readStorage(STACK_KEY,null),valid=memory?.version===2&&data.generatedAt&&memory.generatedAt===data.generatedAt&&Array.isArray(memory.ids);
  knownInspirationIds=new Set(currentInspirationIds);
  if(valid)memory.ids.forEach(id=>typeof id==='string'&&stackIds.add(id));
 }
 data.topics.forEach(t=>{if(knownInspirationIds.has(t.id))return;knownInspirationIds.add(t.id);if(!firstBatch){stackIds.add(t.id);landingIds.add(t.id);}});
 // Drop stale ids (dismissed, known, trimmed) and cards the feed's diversity rules would hide once dispersed.
 const shown=discoverFeedIds();
 stackIds.forEach(id=>{if(!shown.has(id)){stackIds.delete(id);landingIds.delete(id);}});
}
function saveStackMemory(){
 if(!knownInspirationIds)return;
 try{
  if(stackIds.size||inspirationState.job.status==='running')localStorage.setItem(STACK_KEY,JSON.stringify({version:2,generatedAt:inspirationState.generatedAt,ids:[...stackIds]}));
  else localStorage.removeItem(STACK_KEY);
 }catch{/* The stack still works for this page without storage. */}
}
function withInspirationStack(results){
 stackSlotRendered=stackSlotWanted();
 return stackSlotRendered?[{id:STACK_SLOT_ID,inspirationStack:true},...results]:results;
}
function inspirationStackShell(){
 return `<div class="card inspiration-stack-slot" data-id="${STACK_SLOT_ID}"><button type="button" class="inspiration-stack" data-inspiration-stack><span class="stack-count" aria-hidden="true"></span><span class="stack-scene" aria-hidden="true"><span class="stack-shadow"></span><span class="stack-pile"></span></span><span class="stack-caption" aria-hidden="true"><strong></strong><small></small></span></button></div>`;
}
function stackLayer(t){
 const el=document.createElement('span');el.className='stack-layer';
 if(!t){el.classList.add('ghost');el.innerHTML='<span class="stack-sheet ghost"><i></i><i></i><i></i></span>';return el;}
 el.dataset.stackId=t.id;
 const hash=[...t.id].reduce((h,c)=>(h*31+c.charCodeAt(0))%997,7);
 el.style.setProperty('--jitter',`${(hash%9-4)*.6}deg`);
 const style=directionStyles[t.direction]||'dig';
 el.innerHTML=`<span class="stack-sheet ${style}"><span class="stack-sheet-kicker">${directionPill(t.direction,style)}</span><span class="stack-sheet-title">${E(t.title)}</span><span class="stack-sheet-watermark">${directionGlyph(style)}</span></span>`;
 return el;
}
function syncInspirationStack(feed){
 const slot=feed.querySelector('.inspiration-stack-slot');
 if(!slot){landingIds.clear();return;}
 const list=stackedTopics(),n=list.length,job=inspirationState.job,running=job.status==='running';
 const target=job.target??inspirationState.meta?.requestedCount;
 const readyDone=job.completed??Math.max(inspirationState.available||0,job.generated||0);
 const progress=target?`${Math.min(readyDone,target)}/${target}`:'';
 const en=window.tideI18n?.language==='en';
 const button=slot.querySelector('.inspiration-stack'),pile=slot.querySelector('.stack-pile'),badge=slot.querySelector('.stack-count');
 slot.classList.toggle('is-waiting',!n);
 button.disabled=!n;
 button.setAttribute('aria-label',n?(en?`Expand ${n} new topics`:`展开 ${n} 张新生成的话题`):(en?`Generating new topics${progress?', '+progress+' ready':''}`:`正在生成新话题${progress?'，本批已完成 '+progress:''}`));
 button.setAttribute('aria-disabled',String(!n));
 slot.querySelector('.stack-caption strong').textContent=n?(running?(en?`${n} new topics · Click to expand`:`${n} 张新话题 · 点击展开`):(en?`Click to expand ${n} new topics`:`点击展开 ${n} 张新话题`)):(en?`Preparing${progress?' '+progress:'…'}`:`正在酝酿${progress?' '+progress:'…'}`);
 slot.querySelector('.stack-caption small').textContent=n?(running?(en?`Still generating${progress?' · '+progress:''}, new cards will collect here`:`仍在生成${progress?' · 本批 '+progress:''}，新卡片会继续落在这里`):(en?'All ready — expand to place them in the feed below':'已全部生成，展开后放进下方的话题里')):(en?'New topics collect here without disturbing what you are reading':'新话题会先落在这里，不打扰你正在看的内容');
 badge.textContent=n?(en?`${n} new`:`${n} 张新话题`):'';
 if(n&&slot.dataset.count&&Number(slot.dataset.count)<n&&!reducedMotion.matches)badge.animate([{transform:'scale(1)'},{transform:'scale(1.16)'},{transform:'scale(1)'}],{duration:420,easing:'ease-out'});
 slot.dataset.count=n;
 const wanted=n?list.slice(0,STACK_LAYERS):[null,null,null];
 const layers=[...pile.children],keep=new Set();
 // Layers are keyed by card id; ghosts are interchangeable placeholders.
 const layerFor=(t,i)=>t?layers.find(el=>el.dataset.stackId===t.id):layers.filter(el=>el.classList.contains('ghost'))[i];
 const ordered=wanted.map((t,depth)=>{
  let el=layerFor(t,depth),fresh=false;
  if(!el){el=stackLayer(t);fresh=true;}
  keep.add(el);el.style.setProperty('--d',depth);el.classList.toggle('top',depth===0);
  if(fresh&&t&&landingIds.has(t.id)){
   if(reducedMotion.matches)el.animate([{opacity:0},{opacity:1}],{duration:160,easing:'ease-out'});
   else{el.classList.add('landing');el.addEventListener('animationend',()=>el.classList.remove('landing'),{once:true});}
  }
  return el;
 });
 layers.forEach(el=>{if(!keep.has(el))el.remove();});
 // Paint bottom-to-top so the newest card is last in the DOM as well as highest in 3D.
 ordered.reverse().forEach((el,i)=>{if(pile.children[i]!==el)pile.insertBefore(el,pile.children[i]||null);});
 landingIds.clear();
}
function renderInspirations(sources){
 if(view==='discover'&&(sources||stackSlotWanted()!==stackSlotRendered))flipFeed(sources);else render();
}
// FLIP: measure cards, re-render, then animate each card from where it was (or from the stack) to where it is.
function flipFeed(sources=new Map(),sequence=[]){
 const feed=$('#feed'),reduce=reducedMotion.matches,first=new Map();
 if(!reduce)feed.querySelectorAll('.card').forEach(el=>first.set(el.dataset.id,el.getBoundingClientRect()));
 render();
 const cards=[...feed.querySelectorAll('.card')];
 cards.forEach(el=>el.getAnimations().forEach(a=>{if(a.id==='zg-flip')a.cancel();}));
 const incoming=cards.filter(el=>sources.has(el.dataset.id)).sort((a,b)=>sequence.indexOf(a.dataset.id)-sequence.indexOf(b.dataset.id));
 if(reduce){incoming.forEach(el=>{el.style.animation='none';el.animate([{opacity:0},{opacity:1}],{duration:180,easing:'ease-out'}).id='zg-flip';});return;}
 const last=new Map(cards.map(el=>[el,el.getBoundingClientRect()])),vh=innerHeight;
 const offscreen=r=>r.bottom<-80||r.top>vh+80;
 cards.forEach(el=>{
  const from=first.get(el.dataset.id),to=last.get(el);
  if(!from||sources.has(el.dataset.id)||offscreen(from)&&offscreen(to))return;
  const dx=from.left-to.left,dy=from.top-to.top;
  if(Math.abs(dx)<1&&Math.abs(dy)<1)return;
  el.style.animation='none';
  el.animate([{transform:`translate(${dx}px,${dy}px)`},{transform:'none'}],{duration:560,easing:'cubic-bezier(.22,.8,.24,1)'}).id='zg-flip';
 });
 const step=Math.min(85,720/Math.max(incoming.length,1));
 incoming.forEach((el,i)=>{
  const from=sources.get(el.dataset.id),to=last.get(el);
  const scale=Math.max(.3,Math.min(1,from.width/to.width));
  const dx=from.left+from.width/2-(to.left+to.width/2),dy=from.top+from.height/2-(to.top+to.height/2);
  el.style.animation='none';el.style.position='relative';el.style.zIndex=String(60+incoming.length-i);el.classList.add('is-flying');
  const flight=el.animate([
   {transform:`translate(${dx}px,${dy}px) scale(${scale}) rotate(-7deg)`,opacity:.9},
   {transform:`translate(${dx}px,${dy-34}px) scale(${scale*1.08}) rotate(-3deg)`,opacity:1,offset:.2},
   {transform:'none',opacity:1}
  ],{duration:720,delay:i*step,easing:'cubic-bezier(.3,.7,.2,1)',fill:'backwards'});
  flight.id='zg-flip';
  const done=()=>{el.style.position='';el.style.zIndex='';el.classList.remove('is-flying');};
  flight.addEventListener('finish',done);flight.addEventListener('cancel',done);
 });
}
function disperseInspirationStack(){
 const list=stackedTopics();if(!list.length)return;
 const pile=$('.inspiration-stack-slot .stack-pile'),fallback=pile?.querySelector('.stack-layer.top .stack-sheet')||pile;
 const sources=new Map(),ids=list.map(t=>t.id);
 list.forEach(t=>{const sheet=pile?.querySelector(`.stack-layer[data-stack-id="${CSS.escape(t.id)}"] .stack-sheet`)||fallback;if(sheet)sources.set(t.id,sheet.getBoundingClientRect());});
 stackIds.clear();landingIds.clear();saveStackMemory();
 flipFeed(sources,ids);
 if(!$('.inspiration-stack-slot'))$(`#feed .card[data-id="${CSS.escape(ids[0])}"] .inspiration-cover`)?.focus({preventScroll:true});
}
async function clearInspirationQueue(){
 const en=window.tideI18n?.language==='en';
 try{applyInspirationState(await sessionRequest('/api/inspirations/queue/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}));toast(en?'Cleared queued batches; the active batch will finish.':'已取消排队，当前这批会继续完成。');}
 catch(error){toast((en?'Could not clear queue: ':'未能取消排队：')+error.message);}
}
function refOrigin(r){return [r.source,r.machine].filter(Boolean).join(' · ');}
function inspirationEvidence(t){
 const en=window.tideI18n?.language==='en';
 const sessionIds=[...new Set((t.references||[]).map(r=>r.session_id).filter(Boolean))];
 const urls=[...new Set((t.externalReferences||[]).map(r=>r.url).filter(u=>/^https?:\/\//.test(u)))];
 const history=!sessionIds.length?'':sessionIds.length===1
  ?`<button class="evidence-link" data-open-session="${E(sessionIds[0])}" data-session-title="${E(t.references[0]?.title||'')}" title="${en?`Open this session (${E(refOrigin(t.references[0]||{}))})`:`打开这段会话（${E(refOrigin(t.references[0]||{}))}）`}">${en?'1 chat ↗':'1 段历史 ↗'}</button>`
  :`<button class="evidence-link" data-open="${E(t.id)}" title="${en?'Inspect each session in details':'在详情中查看每段会话'}">${en?`${sessionIds.length} chats ↗`:`${sessionIds.length} 段历史 ↗`}</button>`;
 const ref=(t.externalReferences||[]).find(r=>r.url===urls[0]);
 const sources=!t.externalReferences?.length?(en?'From your history':'历史延伸'):urls.length===1
  ?`<a class="evidence-link" href="${E(urls[0])}" target="_blank" rel="noopener noreferrer" title="${en?`Read source: ${E(ref?.title||ref?.source||'')}`:`阅读原文：${E(ref?.title||ref?.source||'')}`}">${en?'1 source ↗':'1 个原文来源 ↗'}</a>`
  :urls.length>1?`<button class="evidence-link" data-open="${E(t.id)}" title="${en?'Inspect all sources in details':'在详情中查看每个原文'}">${en?`${urls.length} sources ↗`:`${urls.length} 个原文来源 ↗`}</button>`:(en?'0 sources':'0 个原文来源');
 return history?`${history}<span aria-hidden="true">·</span>${sources}`:sources;
}
// Useful/Not useful: one click, the pressed choice undoes it; Not useful offers optional reasons and a short note.
const ratingReasons=['不相关','太浅','看过了','猜错了我','其他'];
const ratingReasonEn={'不相关':'Not relevant','太浅':'Too shallow','看过了':'Seen before','猜错了我':'Misread my interest','其他':'Other'};
function ratingReasonLabel(code,en){return en?(ratingReasonEn[code]||code):code;}
const ratingOpen=new Set(),ratingDrafts=new Map();
function topicRating(t){return ratingDrafts.has(t.id)?ratingDrafts.get(t.id):t.rating||null;}
function ratingHTML(t,where='card'){
 const en=window.tideI18n?.language==='en';
 const r=topicRating(t),value=r?.value||'',open=ratingOpen.has(t.id)&&value==='notUseful';
 const chosen=new Set(r?.reasons||[]);
 const button=(v,label)=>`<button class="rating-choice ${value===v?'is-on':''}" data-rate="${E(t.id)}" data-rate-value="${v}" aria-pressed="${value===v}" title="${value===v?(en?'Click again to undo':'再点一次撤销'):v==='useful'?(en?'This card was useful':'这张卡对我有用'):(en?'This card was not useful':'这张卡没用')}">${label}</button>`;
 const reasonSummary=(r?.reasons||[]).map(x=>ratingReasonLabel(x,en)).join(' · ');
 const said=value==='notUseful'&&!open?`<button class="rating-said" data-rate-edit="${E(t.id)}" title="${E(r.note?(en?`"${r.note}" · Click to edit`:'“'+r.note+'” · 点此修改'):(en?'Add a reason (optional)':'补充原因（可选）'))}">${E(reasonSummary||(r.note?(en?'Note added':'已补一句'):(en?'Why?':'原因？')))}</button>`:'';
 const reasons=open?`<div class="rating-reasons" role="group" aria-label="${en?'Why was this not useful (optional)':'哪里没用（可选）'}"><span class="rating-ask">${en?'What missed?':'哪里不对？'}</span>${ratingReasons.map(x=>`<button class="rating-reason ${chosen.has(x)?'is-on':''}" data-rate-reason="${E(t.id)}" data-reason="${E(x)}" aria-pressed="${chosen.has(x)}">${E(ratingReasonLabel(x,en))}</button>`).join('')}<input class="rating-note" data-rate-note="${E(t.id)}" maxlength="80" placeholder="${en?'Add a short note (Enter to save)':'补一句（回车保存）'}" value="${E(r?.note||'')}" aria-label="${en?'Add a short note on why this was not useful':'补一句为什么没用'}"><button class="rating-close" data-rate-close="${E(t.id)}" aria-label="${en?'Collapse':'收起'}" title="${en?'Collapse':'收起'}">×</button></div>`:'';
 return `<span class="card-rating ${value?'is-rated':''} ${where==='detail'?'detail-rating':''}" data-rating-box="${E(t.id)}">${button('useful',en?'Useful':'有用')}${button('notUseful',en?'Not useful':'没用')}${said}</span>${reasons}`;
}
function afterwardsHTML(t){
 const rows=t.engagement?.sessions||[];if(!rows.length)return '';
 const en=window.tideI18n?.language==='en';
 const when=s=>s?new Date(s).toLocaleDateString(en?'en-US':'zh-CN',{month:'short',day:'numeric'}):'';
 return `<section class="inspiration-afterwards"><div class="inspiration-reference-heading">${en?'Afterwards':'之后'}</div><p>${E(t.engagementText)}</p><ul>${rows.map(r=>{const sid=String(r.sessionId||'').split('#')[0];return `<li><span>${E([r.source,r.machine!=='本机'&&r.machine!=='This machine'?r.machine:'',when(r.lastActive)].filter(Boolean).join(' · '))}</span><span>${r.followups?(en?`${r.followups} follow-ups · ${(r.userChars||0).toLocaleString('en-US')} chars`:`追问 ${r.followups} 轮 · ${(r.userChars||0).toLocaleString('zh-CN')} 字`):(en?'No follow-ups yet':'还没有追问')}${r.minutes?(en?` · ~${r.minutes} min`:` · 约 ${r.minutes} 分钟`):''}${r.activeDays>1?(en?` · ${r.activeDays} days`:` · ${r.activeDays} 天`):''}${r.codeEdits?(en?` · ${r.codeEdits} edits`:` · 改动 ${r.codeEdits} 次`):''}</span>${sid?`<button class="text-button" data-open-session="${E(sid)}">${en?'View chat ↗':'查看会话 ↗'}</button>`:''}</li>`;}).join('')}</ul></section>`;
}
function engagementHTML(t){const en=window.tideI18n?.language==='en';return t.engagementText?`<p class="card-engagement" title="${en?'Your own follow-ups and actions after picking this card':'在选卡后的会话里，你自己的追问与行动'}">${E(t.engagementText)}</p>`:'';}
function refreshRating(id){
 const t=topics.find(t=>t.id===id);if(!t)return;
 document.querySelectorAll(`[data-rating-box="${CSS.escape(id)}"]`).forEach(box=>{
  const next=box.nextElementSibling?.classList.contains('rating-reasons')?box.nextElementSibling:null;
  const holder=document.createElement('div');holder.innerHTML=ratingHTML(t,box.classList.contains('detail-rating')?'detail':'card');
  next?.remove();box.replaceWith(...holder.childNodes);
 });
}
async function rateInspiration(id,value,reasons=[],note=''){
 if(!topics.some(t=>t.id===id))return;
 ratingDrafts.set(id,value?{value,reasons,...(note?{note}:{})}:null);refreshRating(id);
 try{const data=await sessionRequest('/api/inspirations/rating',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,value,reasons,note})});ratingDrafts.delete(id);applyInspirationState(data);refreshRating(id);}
 catch(error){ratingDrafts.delete(id);refreshRating(id);toast((window.tideI18n?.language==='en'?'Rating not saved: ':'评价未保存：')+error.message);}
}
function renderInspirationCard(t,i){
 if(isTaskLikeCard(t))return renderTaskCard(t,i);
 const en=window.tideI18n?.language==='en';
 const style=directionStyles[t.direction]||'dig';
 return `<article class="card inspiration-card ${style}" data-kind="inspiration" data-id="${E(t.id)}" style="animation-delay:${Math.min(i*.035,.2)}s"><button class="inspiration-cover" data-open="${E(t.id)}"><span class="inspiration-kicker"><span class="kicker-tags">${directionPill(t.direction,style)}${contentFormPill(t)}</span></span><h2 data-user-content>${E(t.title)}</h2><span class="inspiration-number"><b>↗</b></span><span class="inspiration-watermark">${directionGlyph(style)}</span></button><div class="card-text"><p class="inspiration-hook">${E(t.hook)}</p>${engagementHTML(t)}<div class="inspiration-evidence">${[...new Set((t.references||[]).map(r=>r.source))].map(s=>badge(s)).join('')}<span class="evidence-links">${inspirationEvidence(t)}</span>${ratingHTML(t)}</div><div class="card-footer"><button class="start-chat" data-open="${E(t.id)}">${en?'Details':'查看详情'} ${icon('arrow-up-right')}</button><div class="card-actions"><button class="known-button" data-inspiration-known="${E(t.id)}" title="${en?'Mark as known':'已了解这个话题'}">${en?'Known':'已了解'}</button><button class="less-button" data-inspiration-dismiss="${E(t.id)}" aria-label="${en?'Dismiss: ':'不感兴趣：'}${E(t.title)}" title="${en?'Dismiss':'不感兴趣'}">${icon('minus')}</button><button class="save-button ${saved.has(t.id)?'saved':''}" data-inspiration-save="${E(t.id)}" aria-pressed="${saved.has(t.id)}" aria-label="${en?'Save: ':'收藏：'}${E(t.title)}">${icon('bookmark')}</button></div></div></div></article>`;
}
function renderInspirationChrome(){
 if(view!=='discover')return;
 const en=window.tideI18n?.language==='en';
 $('#view-panel').hidden=Boolean(query);updateMarkup($('#view-panel'),inspirationPanel());$('#view-panel').classList.add('inspiration-panel');
 $('#empty-state h2').textContent=inspirationState.available?(en?'Recommendations are ready':'推荐已准备好'):inspirationState.job.status==='running'?(en?'Generating recommendations…':'正在生成推荐'):(en?'No recommendations yet':'暂无推荐');
 $('#empty-state p').textContent=inspirationState.available?(en?`${inspirationState.available} ready. Select the button to view.`:`已有 ${inspirationState.available} 张，点击查看。`):inspirationState.job.status==='running'?(en?'Preparing in the background; cards will appear here once ready.':'后台正在准备，生成完成后会自动出现在这里。'):(en?'Select the button below to discover recommendations.':'点击下方按钮生成推荐。');
 $('#reset-feed').hidden=!query;
 if(query){$('#empty-state h2').textContent=en?'No matching recommendations':'没有匹配的推荐';$('#empty-state p').textContent=en?'Try another keyword or clear the search.':'换个关键词，或清除搜索查看已有推荐。';$('#reset-feed').textContent=en?'Clear search':'清除搜索';}
 else if(inspirationState.loading){$('#empty-state h2').textContent=en?'Loading recommendations…':'正在读取推荐…';$('#empty-state p').textContent='';}
}
async function inspirationFeedback(id,value){
 try{const data=await sessionRequest('/api/inspirations/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,value})});applyInspirationState(data);return true;}
 catch(error){toast((window.tideI18n?.language==='en'?'Feedback not saved: ':'反馈未保存：')+error.message);return false;}
}
function handoffHint(){
 return window.tideI18n?.language==='en'?'In your agent chat, invoke /tide and select this card to continue exploring.':'在你的 Agent 中输入 /tide 并选择这张卡片，即可继续深入交流。';
}
function skillInstallHTML(t){
 const meta=t.skillMeta;if(!meta?.installCommand)return '';
 const en=window.tideI18n?.language==='en';
 const repo=safeURL(meta.repositoryUrl)?`<a href="${E(meta.repositoryUrl)}" target="_blank" rel="noopener noreferrer">GitHub ↗</a>`:'';
 const copyBtn=`<button type="button" class="text-button skill-copy-btn" data-copy-skill-cmd="${E(meta.installCommand)}" style="margin-left:auto">${en?'Copy':'复制命令'}</button>`;
 return `<div class="skill-install-box"><small>${en?'Public Skill (skills.sh)':'公开 Skill（skills.sh）'}${meta.installs?` · ${Number(meta.installs).toLocaleString()} installs`:''} ${repo}${copyBtn}</small><code data-user-content>${E(meta.installCommand)}</code></div>`;
}
function detailSaveButtonHTML(t){
 const en=window.tideI18n?.language==='en';
 const isSaved=saved.has(t.id);
 return `<button type="button" class="outline-button detail-save-btn ${isSaved?'saved':''}" data-inspiration-save="${E(t.id)}" aria-pressed="${isSaved}">${icon('bookmark')}${isSaved?(en?'Saved':'已收藏'):(en?'Save':'收藏')}</button>`;
}
function openInspiration(id){
 const t=topics.find(t=>t.id===id);if(!t)return;
 if(isTaskLikeCard(t))return openTaskCard(t);
 const en=window.tideI18n?.language==='en';
 openingTopicId=id;currentHandoff=null;
 const style=directionStyles[t.direction]||'dig';
 const related=(t.references||[]).length?`<div class="inspiration-reference-heading">${en?'Related sessions':'相关讨论'}</div><div class="inspiration-reference-list">${t.references.map(r=>`<article>${badge(r.source)}<div><small>${E(refOrigin(r))}</small><strong>${E(r.title||'')}</strong><blockquote>${E(r.quote||'')}</blockquote>${r.session_id?`<button class="text-button" data-open-session="${E(r.session_id)}" data-session-title="${E(r.title||'')}">${en?'View session ↗':'查看会话 ↗'}</button>`:''}</div></article>`).join('')}</div>`:'';
 const dirTag=inspirationLabel(t.direction);
 const formTag=contentFormLabel(t);
 info(`<span class="inspiration-dialog-tag ${style}">${directionGlyph(style)}${E(dirTag)}</span>${formTag&&formTag!==dirTag?`<span class="inspiration-dialog-tag form-pill">${E(formTag)}</span>`:''}<h2 id="info-title" data-user-content>${E(t.title)}</h2><p class="inspiration-intro" data-user-content>${E(t.hook)}</p>${skillInstallHTML(t)}<div class="detail-tone ${style}"><div class="detail-rating-row">${detailSaveButtonHTML(t)}<span>${en?'Was this useful?':'这张卡对你'}</span>${ratingHTML(t,'detail')}</div>${afterwardsHTML(t)}</div>${related}${externalReferencesHTML(t)}<p class="handoff-hint">${E(handoffHint())}</p>`);
 $('#info-dialog').classList.add('inspiration-detail');
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.mixerText&&b.dataset.mixerEffect){
  return toggleInterestPreference(b.dataset.mixerText,b.dataset.mixerEffect);
 }
 if(b.dataset.rate){
  const id=b.dataset.rate,v=b.dataset.rateValue,t=topics.find(t=>t.id===id);if(!t)return;
  if(topicRating(t)?.value===v){ratingOpen.delete(id);return rateInspiration(id,'');}
  v==='notUseful'?ratingOpen.add(id):ratingOpen.delete(id);
  return rateInspiration(id,v);
 }
 if(b.dataset.rateEdit){ratingOpen.add(b.dataset.rateEdit);return refreshRating(b.dataset.rateEdit);}
 if(b.dataset.rateClose){ratingOpen.delete(b.dataset.rateClose);return refreshRating(b.dataset.rateClose);}
 if(b.dataset.rateReason){
  const id=b.dataset.rateReason,t=topics.find(t=>t.id===id);if(!t)return;
  const r=topicRating(t)||{},chosen=new Set(r.reasons||[]);
  chosen.has(b.dataset.reason)?chosen.delete(b.dataset.reason):chosen.add(b.dataset.reason);
  const note=document.querySelector(`[data-rate-note="${CSS.escape(id)}"]`)?.value.trim()||r.note||'';
  ratingOpen.delete(id);
  return rateInspiration(id,'notUseful',ratingReasons.filter(x=>chosen.has(x)),note);
 }
 if(b.dataset.inspirationStack!==undefined&&b.getAttribute('aria-disabled')!=='true')disperseInspirationStack();
 if(b.dataset.inspirationDirection){inspirationState.direction=b.dataset.inspirationDirection;render();}
 if(b.dataset.inspirationKnown)await inspirationFeedback(b.dataset.inspirationKnown,'known');
 if(b.dataset.inspirationDismiss)await inspirationFeedback(b.dataset.inspirationDismiss,'dismissed');
 if(b.dataset.copySkillCmd){
  try{await navigator.clipboard.writeText(b.dataset.copySkillCmd);toast(window.tideI18n?.language==='en'?'Install command copied':'已复制安装命令');}
  catch{toast(window.tideI18n?.language==='en'?'Could not copy command':'未能复制命令');}
  return;
 }
 if(b.dataset.inspirationSave){
  const id=b.dataset.inspirationSave,wasSaved=saved.has(id);
  wasSaved?saved.delete(id):saved.add(id);
  persist('tide-saved',[...saved]);
  render();
  const ok=await inspirationFeedback(id,saved.has(id)?'saved':'');
  if(!ok){wasSaved?saved.add(id):saved.delete(id);persist('tide-saved',[...saved]);render();}
  if(openingTopicId===id&&$('#info-dialog[open]'))openInspiration(id);
 }
 const action=b.dataset.inspirationAction;
 if(action==='generate')generateInspirations();
 if(action==='clear-queue')clearInspirationQueue();
});

document.addEventListener('keydown',e=>{
 const input=e.target.closest?.('input[data-rate-note]');if(!input||e.isComposing)return;
 const id=input.dataset.rateNote,t=topics.find(t=>t.id===id);if(!t)return;
 if(e.key==='Escape'){e.preventDefault();e.stopPropagation();ratingOpen.delete(id);return refreshRating(id);}
 if(e.key!=='Enter')return;
 e.preventDefault();ratingOpen.delete(id);
 rateInspiration(id,'notUseful',topicRating(t)?.reasons||[],input.value.trim());
});
function externalReferencesHTML(t){
 const refs=t.externalReferences||[];if(!refs.length)return '';
 const en=window.tideI18n?.language==='en';
 return `<div class="inspiration-reference-heading">${en?'Sources':'原文来源'}</div><div class="inspiration-reference-list">${refs.map(r=>`<article class="external-reference"><div><small>${E(r.source)} · ${r.published?E(new Date(r.published).toLocaleDateString(en?'en-US':'zh-CN')):r.seed?(en?'Legacy entry · no URL':'旧版题库记录 · 无原文链接'):(en?'Date unknown':'日期未知')}</small><strong>${E(r.title)}</strong><blockquote>${E(r.quote)}</blockquote><small>${en?'Evidence: ':'推荐依据：'}${r.evidenceType==='search-snippet'?(en?'Web search snippet, full post not verified':'网页搜索摘录，未核对帖子全文'):r.evidenceType==='feed-body'?(en?'RSS body excerpt, not independently verified':'RSS 正文摘录，未独立核实'):r.evidenceType==='page-excerpt'?(en?'Page excerpt and discovery summary':'已读取页面正文片段及发现摘要，未独立核实'):(en?'Source summary, full text not verified':'来源摘要，尚未核对全文')}${r.kind==='community'?(en?'; community post, not verified fact':'；社区分享不代表已验证事实'):''}${en?'.':'。'}</small>${/^https?:\/\//.test(r.url)?`<a href="${E(r.url)}" target="_blank" rel="noopener noreferrer">${en?'Open original source ↗':'阅读原始来源 ↗'}</a>`:''}</div></article>`).join('')}</div>`;
}

// Stream complete snapshots so reconnects recover every completed card without duplicates.
async function streamInspirations(){
 let reader;
 try{
  const response=await fetch('/api/inspirations/stream',{headers:{'X-Tide-Local':'1','X-Tide-Locale':window.tideI18n?.language||navigator.language},cache:'no-store'});
  if(!response.ok||!response.body)throw new Error('stream unavailable');
  inspirationStreaming=true;
  reader=response.body.getReader();const decoder=new TextDecoder();let pending='';
  while(true){
   const {value,done}=await reader.read();if(done)break;
   pending+=decoder.decode(value,{stream:true});
   let end;while((end=pending.indexOf('\n'))!==-1){
    const line=pending.slice(0,end);pending=pending.slice(end+1);
    if(line.trim()){try{applyInspirationState(JSON.parse(line));}catch{/* Ignore malformed NDJSON line */}}
   }
  }
 }catch(error){/* Existing polling remains available if the streaming connection drops. */}
 finally{
  inspirationStreaming=false;if(reader)reader.releaseLock();
  setTimeout(streamInspirations,1500);
 }
}
streamInspirations();

// Optional source imagery is fetched after cards render, never by the recommendation LLM.
const sourceImageCache=new Map(),sourceImageObserved=new WeakSet(),sourceImageQueued=new Set();
const sourceImageQueue=[];let sourceImageActive=0;
function applySourceImage(id,result){
 if(!result?.image?.url)return;
 let url;try{url=new URL(result.image.url);if(url.protocol!=='https:'||url.username||url.password)return;}catch{return;}
 document.querySelectorAll('.inspiration-card').forEach(card=>{
  if(card.dataset.id!==id)return;
  const cover=card.querySelector('.inspiration-cover');
  if(!cover||cover.querySelector('.inspiration-source-image'))return;
  const img=document.createElement('img');img.className='inspiration-source-image';img.alt='';
  img.loading='lazy';img.decoding='async';img.referrerPolicy='no-referrer';img.fetchPriority='low';
  let timer;
  const fail=()=>{clearTimeout(timer);img.remove();sourceImageCache.set(id,{image:null});};
  img.addEventListener('error',fail,{once:true});
  img.addEventListener('load',()=>{
   clearTimeout(timer);
   if(img.naturalWidth<120||img.naturalHeight<80){fail();return;}
   cover.classList.add('has-source-image');
   const credit=document.createElement('span');credit.className='inspiration-image-credit';
   credit.textContent=(window.tideI18n?.language==='en'?'Image from ':'配图来自 ')+(result.image.source||url.hostname);cover.append(credit);
  },{once:true});
  img.src=url.href;cover.prepend(img);timer=setTimeout(fail,6000);
 });
}
async function drainSourceImages(){
 if(sourceImageActive>=2||!sourceImageQueue.length)return;
 const task=sourceImageQueue.shift();sourceImageActive++;
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),4500);
 try{
  const response=await fetch('/api/inspirations/image?id='+encodeURIComponent(task.id),{headers:{'X-Tide-Local':'1','X-Tide-Locale':navigator.language},signal:controller.signal});
  if(!response.ok)throw new Error('No preview');
  const result=await response.json();
  if(result.pending&&task.attempt<2){setTimeout(()=>{sourceImageQueue.push({...task,attempt:task.attempt+1});drainSourceImages();},1500);}
  else{sourceImageCache.set(task.id,result);applySourceImage(task.id,result);}
 }catch{sourceImageCache.set(task.id,{image:null});}
 finally{clearTimeout(timer);sourceImageActive--;drainSourceImages();}
}
const sourceImageObserver=new IntersectionObserver(entries=>{
 entries.forEach(entry=>{
  if(!entry.isIntersecting)return;
  sourceImageObserver.unobserve(entry.target);
  const id=entry.target.dataset.id;
  if(sourceImageCache.has(id)){applySourceImage(id,sourceImageCache.get(id));return;}
  if(sourceImageQueued.has(id))return;
  sourceImageQueued.add(id);sourceImageQueue.push({id,attempt:0});drainSourceImages();
 });
},{rootMargin:'180px'});
window.prepareInspirationImages=feed=>{
 feed.querySelectorAll('.inspiration-card').forEach(card=>{
  if(sourceImageObserved.has(card))return;
  sourceImageObserved.add(card);
  const topic=topics.find(t=>t.id===card.dataset.id);
  if(!topic?.externalReferences?.some(r=>!r.seed&&r.url))return;
  sourceImageObserver.observe(card);
 });
};
window.prepareInspirationImages(document.querySelector('#feed'));

function renderTaskCard(t,i){
 const en=window.tideI18n?.language==='en';
 const purpose=t.taskPurpose||t.task?.purpose||'';
 const tag=t.isSkillRecommendation?(en?'Agent Skill':'实用技能'):t.todo?(en?'Open Task':'待办事项'):purpose==='fun'?(en?'Mini Game':'互动试玩'):(en?'Mini Build':'动手项目');
 const saveBtn=t.todo?'':`<button class="save-button ${saved.has(t.id)?'saved':''}" data-inspiration-save="${E(t.id)}" aria-pressed="${saved.has(t.id)}" aria-label="${en?'Save: ':'收藏：'}${E(t.title)}">${icon('bookmark')}</button>`;
 return `<article class="card inspiration-card task-recommendation" data-id="${E(t.id)}"><div class="card-body"><span class="kicker-tags"><span class="type-pill task-type-pill"><span>${E(tag)}</span></span></span><h3 data-user-content><button class="text-button" data-open="${E(t.id)}">${E(t.title)}</button></h3><p data-user-content>${E(t.hook)}</p>${t.task?.deliverable?`<p>${en?'Deliverable: ':'产物：'}<span data-user-content>${E(t.task.deliverable)}</span></p>`:''}${engagementHTML(t)}<div class="card-actions"><button class="outline-button" data-open="${E(t.id)}">${t.todo?(en?'View next step':'查看下一步'):(en?'Details':'查看详情')}</button>${saveBtn}</div></div></article>`;
}
function openTaskCard(t){
 openingTopicId=t.id;currentHandoff=null;
 const en=window.tideI18n?.language==='en';
 const steps=Array.isArray(t.task?.steps)&&t.task.steps.length?`<ol>${t.task.steps.map(x=>`<li data-user-content>${E(x)}</li>`).join('')}</ol>`:'';
 const related=(t.references||[]).length?`<div class="inspiration-reference-heading">${en?'Related chats':'相关讨论'}</div><div class="inspiration-reference-list">${t.references.map(r=>`<article>${badge(r.source)}<div><small>${E(refOrigin(r))}</small><strong>${E(r.title||'')}</strong><blockquote>${E(r.quote||'')}</blockquote></div></article>`).join('')}</div>`:'';
 const actions=t.todo?(en?[['done','Completed'],['later','Later'],['cancel','No longer needed'],['resume','Resume task']]:[['done','已完成'],['later','稍后继续'],['cancel','不再需要'],['resume','恢复待办']]):(en?[['liked',saved.has(t.id)?'Saved':'Save'],['later','Do later'],['tried','Tried it'],['dismissed','Dismiss']]:[['liked',saved.has(t.id)?'已收藏':'收藏'],['later','稍后再做'],['tried','试过了'],['dismissed','不感兴趣']]);
 const ratingRow=t.todo?'':`<div class="detail-rating-row"><span>${en?'How was this card?':'这张卡对你'}</span>${ratingHTML(t,'detail')}</div>`;
 const afterwards=afterwardsHTML(t);
 const toneBlock=(ratingRow||afterwards)?`<div class="detail-tone build">${ratingRow}${afterwards}</div>`:'';
 info(`<h2 id="info-title" data-user-content>${E(t.title)}</h2><p class="inspiration-intro" data-user-content>${E(t.hook)}</p>${t.todo?`<p>${en?'Next step: ':'下一步：'}<span data-user-content>${E(t.nextStep)}</span></p>`:`${t.task?.deliverable?`<p>${en?'Deliverable: ':'产物：'}<span data-user-content>${E(t.task.deliverable)}</span></p>`:''}${steps}`}${skillInstallHTML(t)}${toneBlock}<p id="task-message" role="status"></p><div class="handoff-actions">${actions.map(([value,label])=>`<button class="outline-button" data-task-feedback="${value}" data-task-id="${E(t.id)}">${label}</button>`).join('')}</div>${related}${externalReferencesHTML(t)}<p class="handoff-hint">${E(handoffHint())}</p>`);
 $('#info-dialog').classList.add('inspiration-detail');
}
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-task-feedback]');if(!button)return;
 const id=button.dataset.taskId;
 const rawVal=button.dataset.taskFeedback;
 const wasSaved=saved.has(id);
 const val=rawVal==='liked'&&wasSaved?'clear':rawVal;
 try{
  if(val==='liked'){saved.add(id);persist('tide-saved',[...saved]);}
  else if(val==='clear'){saved.delete(id);persist('tide-saved',[...saved]);}
  await sessionRequest('/api/feed/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,value:val})});
  closeInfo();await loadInspirations();toast(window.tideI18n?.language==='en'?'Updated':'已更新');
 }catch(error){
  if(val==='liked'&&!wasSaved){saved.delete(id);persist('tide-saved',[...saved]);}
  else if(val==='clear'&&wasSaved){saved.add(id);persist('tide-saved',[...saved]);}
  if($('#task-message'))$('#task-message').textContent=error.message;
 }
});

window.addEventListener('tide-language-change',async()=>{await loadSetup();await loadInspirations();});
