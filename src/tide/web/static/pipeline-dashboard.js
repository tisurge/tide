'use strict';
(() => {
 let snapshot=null, stage='understanding', selected=null, recordPath=[], offset=0, query='', page=null, serial=0, language='zh-CN', rawMode=false;
 const $=id=>document.getElementById(id), tr=(zh,en)=>language==='en'?en:zh;
 const el=(tag,text,cls)=>{const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;};
 const bytes=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':n>=1024?(n/1024).toFixed(1)+' KB':n+' B';
 const names={'pipeline-pane':['推荐概览','Recommendation overview'],'jobs-panel':['后台任务','Background jobs'],'history-pane':['历史与反馈','History & feedback'],'settings-pane':['配置与来源','Settings & sources']};
 let currentPane=null;
 function navigate(id){if(!names[id])id='pipeline-pane';if(currentPane!==id){closeRecord();currentPane=id;requestAnimationFrame(()=>window.scrollTo(0,0));}document.querySelectorAll('.workspace-pane').forEach(n=>n.hidden=n.id!==id);document.querySelectorAll('[data-pane]').forEach(n=>{n.classList.toggle('nav-active',n.dataset.pane===id);n.setAttribute('aria-current',n.dataset.pane===id?'page':'false');});$('page-title').textContent=names[id][language==='en'?1:0];if(id==='jobs-panel')(window.tideOpenJobs||refreshJobs)();if(id==='history-pane')refreshHistory();if(id==='settings-pane')window.tideEnsureSources?.();}
 document.querySelectorAll('[data-pane]').forEach(n=>n.onclick=()=>{history.pushState(null,'','#'+n.dataset.pane);navigate(n.dataset.pane);});
 window.addEventListener('hashchange',()=>navigate(location.hash.slice(1)));
 document.addEventListener('click',event=>{const link=event.target.closest('a[href^="#"]'),id=link?.getAttribute('href').slice(1);if(names[id]){event.preventDefault();history.pushState(null,'','#'+id);navigate(id);}});
 // Functional groups, not sequential execution gates. Every dataset stays inspectable.
 const modules=[
  ['understanding','Tide 对我的理解','What Tide understands','跨会话提炼的工作流、长期主题、细分兴趣与已读取的会话依据','Cross-session workflows, recurring themes, interests and conversation evidence'],
  ['sources','找到的素材与筛选','Found sources & screening','按兴趣检索、公开科技与技能发现、订阅源及素材筛选结论','Interest search, public tech & skill discovery, feeds and screening decisions'],
  ['generation','当前推荐与待办','Recommendations & todos','已生成的推荐池卡片与会话待办（反馈与互动历史可在左侧「历史与反馈」查看）','Generated recommendation cards and session todos (feedback & history live in History & feedback)']
 ];
 const resultKinds={
  'user-synthesis.json':['跨会话工作流与主题','Cross-session synthesis','跨会话语义归并出的高频工作流、持续主题与主线项目，供阅读、技能与产物建议复用。','Cross-session recurring workflows, merged themes and active projects reused across reading, skills and artifacts.'],
  'user-understanding.json':['细分兴趣与近期关注','Interests & recent focus','从新增会话持续提取的细粒度兴趣、偏好与问题，供搜索与选材复用。','Fine-grained interests, preferences and questions updated from new sessions for search and selection.'],
  transcripts:['已读取的对话','Conversations read','Tide 已读取的本地/远程会话快照，可展开核对原文消息。','Local/remote conversation snapshots read by Tide. Expand to inspect messages.'],
  'targeted-discoveries.json':['定向兴趣检索','Interest search','按你的兴趣方向检索到的公开文章与项目素材。','Public articles and projects found from your interest topics.'],
  'keyword-discoveries.json':['关键词检索','Keyword search','通过相关关键词检索到的候选内容。','Candidate content found via related keywords.'],
  'open-discoveries.json':['公开科技发现','Public tech discovery','AI 与科技领域公开检索得到的候选内容，补足探索广度。','Public AI and technology discoveries to broaden exploration beyond your immediate tasks.'],
  'skills-sh-discoveries.json':['公开技能发现','Public Agent Skills','从公开技能目录检索到、匹配你高频工作流的 Agent Skill 候选。','Public Agent Skill candidates matched to your recurring workflows.'],
  'discoveries.json':['订阅源内容','Feed content','从已启用 RSS/订阅源收集的候选内容。','Candidate content collected from enabled RSS feeds.'],
  'material-quality.json':['素材筛选结论','Source screening','每条素材通过或淘汰的质检结论与依据，跨客户端复用。','Reusable source acceptance and rejection decisions with evidence.'],
  cards:['推荐池卡片','Recommendation cards','已生成的全部知识、技能与产物卡片（含已交付记录；待读数量见上方统计）。','All generated knowledge, skill and artifact cards, including previously delivered records.'],
  todos:['识别到的待办','Session todos','从会话识别的未完成事项及其当前状态，包含已完成记录。','Work identified in conversations and its status, including completed items.']
 };
 const datasetKey=item=>item.id.slice(item.id.indexOf(':')+1);
 const resultInfo=item=>resultKinds[datasetKey(item)];
 const datasetName=item=>resultInfo(item)?.[language==='en'?1:0]||(language==='en'?item.labelEn:item.label);
 function groupFor(id){return {sessions:'understanding',understanding:'understanding',search:'sources',sources:'sources',selection:'sources',generation:'generation',delivery:'generation',feedback:'generation'}[id];}
 let liveJobs=null, liveAt=0, stock=null, graphBusy=false, categorySignature='', listSignature='', overviewSignature='';
 function moduleFor(item){
  if(item.stage==='sources'&&/transcripts|selected_imports|remote-sessions/.test(item.id))return 'understanding';
  return groupFor(item.stage)||'generation';
 }
 function fresh(){return liveAt&&Date.now()-liveAt<15000;}
 function moduleRows(){return snapshot.datasets.filter(x=>moduleFor(x)===stage);}
 function renderOverview(){
  const active=liveJobs?.active||[], latest=liveJobs?.history?.[0], issues=snapshot.datasets.filter(x=>x.status==='unreadable');
  const cov=stock?.sessionCoverage||null, todoReady=stock?.todos?.actionable;
  const nextOverview=JSON.stringify([language,fresh(),stock?.available,stock?.capacity,cov?.analyzed,cov?.chunks,cov?.sessions,todoReady,active.length>0,latest?.status,issues.length]);
  if(nextOverview!==overviewSignature){overviewSignature=nextOverview;
  const root=$('pipeline-metrics');root.replaceChildren();root.className='overview-status';
  const available=el('a','','overview-ready');available.href='/#discover';
  const stockCount=stock?(stock.capacity?`${stock.available} / ${stock.capacity}`:String(stock.available)):'—';
  available.append(el('strong',stockCount),el('span',tr('待读推荐','ready cards')));root.append(available);
  if(cov&&(cov.chunks||cov.sessions)){
   const covPill=el('span','','overview-kpi');
   const covVal=cov.chunks?`${cov.analyzed??0} / ${cov.chunks}`:String(cov.sessions??0);
   covPill.append(el('strong',covVal),el('span',cov.chunks?tr('已理解分块','analyzed chunks'):tr('已读取会话','sessions read')));
   root.append(covPill);
  }
  if(typeof todoReady==='number'){
   const todoPill=el('span','','overview-kpi');
   todoPill.append(el('strong',String(todoReady)),el('span',tr('条待办','open todos')));
   root.append(todoPill);
  }
  const state=el('span','','overview-state');
  state.classList.toggle('working',fresh()&&active.length>0);
  const needsAttention=!active.length&&latest&&['failed','partial'].includes(latest.status);
  state.textContent=!fresh()?tr('状态暂未更新','Status update unavailable'):active.length?tr('后台正在更新','Updating in background'):needsAttention?tr('上次更新未完成','Last update incomplete'):tr('已更新','Up to date');
  root.append(state);
  if(issues.length){const warning=el('span',tr(`${issues.length} 份数据读取失败`,`${issues.length} datasets unavailable`),'overview-issue');root.append(warning);}
  }
  const signature=JSON.stringify([language,stage]);if(signature===categorySignature)return;categorySignature=signature;
  const flow=$('pipeline-stages');flow.className='overview-tabs';flow.replaceChildren();flow.setAttribute('aria-label',tr('推荐数据分类','Recommendation data categories'));
  modules.forEach(([id,zh,en,desc,descEn])=>{
   const button=el('button',tr(zh,en),'overview-tab'+(stage===id?' selected':''));
   button.dataset.module=id;button.setAttribute('aria-pressed',String(stage===id));button.title=tr(desc,descEn);
   button.onclick=()=>{closeRecord();stage=id;selected=null;recordPath=[];rawMode=false;offset=0;query='';$('cache-query').value='';++serial;renderOverview();renderDatasets();selectFirst();};flow.append(button);
  });
 }
 async function refreshGraph(){
  if(graphBusy||document.hidden||$('pipeline-pane').hidden)return;graphBusy=true;
  try{
   const nextSnap=await api('/api/feed/pipeline',{});
   snapshot=nextSnap;
   if(selected){const next=snapshot.datasets.find(x=>x.id===selected.id);if(next){const changed=next.updatedAt!==selected.updatedAt||next.count!==selected.count||next.status!==selected.status;selected=next;if(changed)read(true);}}
   if(snapshot){renderOverview();renderDatasets();}
  }catch{
   const statusEl=$('pipeline-metrics');
   if(statusEl)statusEl.textContent=tr('连接中断，稍后自动重试…','Connection lost, retrying shortly…');
  }finally{graphBusy=false;}
 }
 window.addEventListener('tide-jobs-updated',event=>{
  if(event.detail){liveJobs=event.detail.jobs;stock=event.detail.status;liveAt=event.detail.at||Date.now();if(snapshot)renderOverview();}
 });
 setInterval(refreshGraph,8000);
 function chooseDataset(item){selected=item;recordPath=rawMode?[]:(item.entryPath||[]);offset=0;query='';$('cache-query').value='';renderDatasets();read();}
 function renderDatasets(){
  const s=modules.find(x=>x[0]===stage);$('stage-title').textContent=tr('数据目录','Datasets');$('module-description').textContent=s[language==='en'?4:3];
  $('overview-language').hidden=stage!=='understanding';
  const all=moduleRows(), rows=all.filter(x=>$('show-empty').checked||(x.status!=='missing'&&(x.count>0||x.status==='unreadable')));
  const signature=JSON.stringify([language,stage,selected?.id,$('show-empty').checked,rows]);
  if(signature!==listSignature){listSignature=signature;
   const order=Object.keys(resultKinds);rows.sort((a,b)=>(order.indexOf(datasetKey(a))<0?999:order.indexOf(datasetKey(a)))-(order.indexOf(datasetKey(b))<0?999:order.indexOf(datasetKey(b))));
   const root=$('dataset-list'),technical=$('technical-list');root.replaceChildren();technical.replaceChildren();
   const sections=new Map();
   for(const item of rows){const info=resultInfo(item), button=el('button','','dataset-item'+(selected?.id===item.id?' selected':''));button.dataset.datasetId=item.id;button.setAttribute('aria-pressed',String(selected?.id===item.id));
    button.append(el('strong',datasetName(item)),el('small',item.status==='missing'?tr('尚无数据','No data yet'):item.status==='unreadable'?tr('读取失败','Could not read'):info?item.count.toLocaleString()+' '+tr('条记录','records'):tr('查看记录与字段','Inspect records and fields')));
    button.onclick=()=>chooseDataset(item);
    if(info)root.append(button);
    else{const key=datasetKey(item), section=/context-state|revisions|language-state|analyses|memory_inputs|understood_work|profiles/.test(key)?tr('会话分析细节','Conversation analysis details'):/todoScans|todoCoverage/.test(key)?tr('待办检查情况','Todo scan details'):/feedback|selection|exposures|web|behavior|source-stats/.test(key)?tr('互动与曝光底账','Feedback & exposure ledgers'):/jobs|jobHistory|batches|deliveries|budget/.test(key)?tr('任务与交付记录','Job & delivery records'):tr('其他技术数据','Other technical data');
     if(!sections.has(section)){const group=el('div','','technical-section');group.append(el('h4',section));technical.append(group);sections.set(section,group);}sections.get(section).append(button);}
   }
   if(!rows.some(resultInfo))root.append(el('p',tr('还没有已保存的结果。产生结果后会显示在这里。','No saved results yet. They will appear here when available.'),'empty-state'));
   if(!technical.children.length)technical.append(el('p',tr('暂无技术记录，可勾选下方选项查看全部数据入口。','No technical records yet. Enable the option below to see every dataset.')));
   if(selected&&!resultInfo(selected))setDisclosure('technical-toggle','technical-datasets',true);
  }
  if(!selected){$('dataset-title').textContent=tr('尚无可展示的结果','No results to display yet');$('dataset-meta').textContent=tr('这里会显示已保存的内容。运行数据中可查看全部数据集。','Saved content will appear here. All datasets remain accessible under runtime data.');$('dataset-description').textContent='';$('cache-records').replaceChildren();$('cache-breadcrumbs').replaceChildren();$('cache-notice').textContent='';$('cache-search').hidden=true;$('cache-prev').disabled=true;$('cache-next').disabled=true;$('cache-page').textContent='';$('dataset-info-toggle').disabled=true;setDisclosure('dataset-info-toggle','record-technical',false);}
 }
 function applyDatasetHeader(item){
  $('cache-search').hidden=false;$('dataset-title').textContent=datasetName(item);$('dataset-description').textContent=resultInfo(item)?.[language==='en'?3:2]||tr('内部运行记录，可展开逐项检查。','Internal runtime records. Expand to inspect each field.');$('dataset-info-toggle').disabled=false;$('record-origin').textContent=(language==='en'?item.labelEn:item.label)+' · '+item.id+' · '+item.file+' · '+bytes(item.bytes);document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===String(rawMode))));$('dataset-meta').textContent=(resultInfo(item)?item.count.toLocaleString()+' '+tr('条记录','records'):tr('内部记录','Internal records'))+(item.updatedAt?' · '+tr('更新于 ','Updated ')+stamp(item.updatedAt):'');
 }
 async function read(preserveDetail=false){
  if(!preserveDetail)closeRecord();const ticket=++serial;const item=selected;if(!item)return;
  applyDatasetHeader(item);$('cache-notice').textContent=tr('读取本地缓存…','Reading local cache…');
  $('cache-records').replaceChildren();$('cache-prev').disabled=true;$('cache-next').disabled=true;
  try{const result=await api('/api/feed/pipeline',{dataset:item.id,path:recordPath,offset,query,limit:12});if(ticket!==serial||selected?.id!==item.id)return;page=result;renderRecords();$('cache-notice').textContent='';}catch(error){if(ticket===serial)$('cache-notice').textContent=error.message;}
 }
 function drill(key){recordPath=[...recordPath,key];offset=0;query='';$('cache-query').value='';read();}
 function pill(text,cls=''){return el('span',text,'data-pill '+cls);}
 function stamp(value){if(!value)return '—';const n=Number(value);const d=new Date(Number.isFinite(n)?n*1000:value);return Number.isNaN(d.valueOf())?String(value).slice(0,40):d.toLocaleString(language==='en'?'en-US':'zh-CN',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});}
 const fieldNames={items:['记录','Records'],action:['相关事项','Related work'],interestIds:['兴趣线索','Interest signals'],understanding:['兴趣与需求','Interests and needs'],supply:['素材进度','Supply progress'],sampled:['本批素材','Material in this batch'],tried:['本次已处理','Processed this run'],understandingPending:['待分析分块','Analysis pending'],user:['你','You'],assistant:['助手','Assistant'],topic:['主题','Topic'],interest:['兴趣','Interest'],preference:['偏好','Preference'],goal:['目标','Goal'],question:['问题','Question'],progress:['进展','Progress'],decision:['决定','Decision'],waiting:['等待中','Waiting'],cancelled:['已取消','Cancelled'],private_term:['私有词项','Private term'],subject:['内容','Subject'],quote:['依据摘录','Evidence excerpt'],messageId:['消息标识','Message ID'],confidence:['置信度','Confidence'],todoScans:['待办扫描进度','Todo scan checkpoints'],coverage:['分析覆盖情况','Analysis coverage'],revisions:['会话内容版本','Session revisions'],checkedAt:['检查时间','Last checked'],pending:['尚待检查','Pending'],readErrors:['读取失败','Read errors'],backfillRemaining:['待检查的较早会话','Older conversations pending'],hashes:['已处理消息标识','Processed message IDs'],version:['版本标识','Version ID'],language:['语言','Language'],votes:['语言判断依据','Language evidence'],theme:['主题','Theme'],learningFocus:['关注的问题','Learning focus'],knowledge:['已有知识','Prior knowledge'],preferences:['偏好','Preferences'],topicUse:['用途','Topic use'],privateTerms:['私有词项','Private terms'],session_id:['会话 ID','Session ID'],key:['记录 ID','Record ID'],lastUsedAt:['最近使用','Last used'],title:['标题','Title'],text:['正文','Text'],summary:['摘要','Summary'],hook:['简述','Summary'],status:['状态','Status'],source:['来源','Source'],quality:['质量分','Quality'],messages:['消息','Messages'],cards:['卡片','Cards'],sessions:['会话','Sessions'],materials:['素材','Materials'],rules:['规则','Rules'],followups:['追问','Follow-ups'],count:['数量','Count'],completed:['已完成','Completed'],requested:['目标','Requested'],bytes:['文件大小','Size'],createdAt:['创建时间','Created'],updatedAt:['更新时间','Updated'],profile:['画像','Profile'],content:['内容分析','Content analysis'],facts:['事实依据','Facts'],keywords:['关键词','Keywords'],references:['会话来源','Session sources'],externalReferences:['公开来源','Public sources'],evidence:['证据','Evidence'],apiKey:['密钥','API key']};
 Object.assign(fieldNames,{provenance:['提取来源','Extraction source'],derivedFromMemory:['来自已有摘要','Derived from memory'],memoryInputs:['已有会话摘要','Existing conversation summaries'],agent:['来源客户端','Source agent'],path:['来源文件','Source file'],originalMessageId:['原消息标识','Original message ID'],sourceUpdatedAt:['摘要覆盖至','Summary coverage watermark'],generatedAt:['摘要生成时间','Summary generated'],raw_session:['原始会话','Original conversation'],current_context:['当前对话','Current conversation'],codex_memory_v1:['Codex 记忆 v1','Codex memory v1'],codex_memory_v2:['Codex 记忆 v2','Codex memory v2'],traex_memory_v1:['TraeX 记忆 v1','TraeX memory v1'],traex_memory_v2:['TraeX 记忆 v2','TraeX memory v2'],trae_session_memory:['Trae 会话记忆','Trae conversation memory'],trae_topic_summary:['Trae 话题摘要','Trae topic summary'],workflow:['高频工作流','Recurring workflow'],workflows:['高频工作流','Recurring workflows'],themes:['长期主题','Recurring themes'],active_project:['主线项目','Active project'],activeProjects:['主线项目','Active projects'],cadence:['触发频次','Cadence'],periodic:['周期性','Periodic'],event_driven:['事件驱动','Event-driven'],on_demand:['按需执行','On demand'],project_phase:['项目阶段','Project phase'],activity:['活跃度','Activity'],high:['高活跃','High'],medium:['中活跃','Medium'],low:['低活跃','Low'],distinctSessions:['跨会话数','Distinct sessions'],distinctDays:['跨天数','Distinct days'],publicTerms:['公开检索词','Public search terms'],toolsOrSkills:['涉及工具/技能','Tools or skills'],triggerHint:['触发场景','Trigger hint'],projectScope:['项目范围','Project scope'],currentStage:['当前阶段','Current stage'],firstSeen:['首次出现','First seen'],lastSeen:['最近活跃','Last seen'],skillMeta:['公开技能信息','Public skill info'],installCommand:['安装命令','Install command'],editorialReview:['编辑质量审查','Editorial review'],unanalyzedPending:['未分析会话数','Unanalyzed sessions'],sourceLimited:['历史截断会话数','Truncated sessions'],selectionEvents:['选卡记录','Card selections']});
 const fieldName=k=>fieldNames[k]?.[language==='en'?1:0]||k;
 function rawRows(root){
  root.className='field-list';
  for(const row of page.rows){const item=el('div','','field-row');item.dataset.userContent='';item.append(el('span',fieldName(String(row.key)),'field-label'));
   if(row.type==='value'){const val=el('div',row.view?.text??row.preview,'field-value');item.append(val);if((row.size||0)>1200){const more=el('button',tr('阅读全文','Read full text'),'text-action');more.onclick=()=>drill(row.key);item.append(more);}}
   else{const button=el('button','','field-expand');button.append(el('span',row.view?.title||tr('展开记录','Explore records')),pill(String(row.size??'')+' '+tr('项','items')),el('span','↗'));button.onclick=()=>drill(row.key);item.append(button);}root.append(item);}
 }
 let detailTicket=0, detailReturnFocus=null, inertElements=[];
 const backdrop=el('div','','reader-backdrop');backdrop.hidden=true;document.body.append(backdrop);
 const drawer=el('aside','','record-drawer');drawer.hidden=true;drawer.setAttribute('role','dialog');drawer.setAttribute('aria-modal','true');document.body.append(drawer);
 function closeRecord(){++detailTicket;drawer.hidden=true;backdrop.hidden=true;document.body.classList.remove('reader-open');inertElements.forEach(n=>n.inert=false);inertElements=[];if(detailReturnFocus?.isConnected)detailReturnFocus.focus({preventScroll:true});detailReturnFocus=null;}
 backdrop.onclick=closeRecord;
 document.addEventListener('keydown',e=>{
  if(drawer.hidden)return;
  if(e.key==='Escape'){e.preventDefault();closeRecord();}
  if(e.key==='Tab'){const targets=[...drawer.querySelectorAll('button,a[href],summary,input')].filter(n=>!n.disabled&&n.getClientRects().length);const first=targets[0],last=targets.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}
 });
 async function detailFields(root,path,ticket,start=0){
  const dataset=selected.id,data=await api('/api/feed/pipeline',{dataset,path,offset:start,limit:50});
  if(ticket!==detailTicket)return;
  if(!start)root.replaceChildren();
  if(data.type==='text')root.append(el('pre',data.text,'detail-value'));
  else for(const row of data.rows){
   if(row.type==='value'){const field=el('div','','detail-field');field.append(el('small',String(row.key)),el('pre',row.view?.text??row.preview,'detail-value'));if(row.size>1200){const more=el('button',tr('读取完整内容','Read complete content'),'text-action');more.onclick=()=>detailFields(field,[...path,row.key],ticket);field.append(more);}root.append(field);}
   else{const group=el('details','','detail-group'),summary=el('summary',String(row.key)+' · '+row.size),body=el('div');group.append(summary,body);let loaded=false;group.ontoggle=()=>{if(group.open&&!loaded){loaded=true;body.textContent=tr('加载中…','Loading…');detailFields(body,[...path,row.key],ticket).catch(e=>{loaded=false;body.textContent=e.message;});}};root.append(group);}
  }
  const next=start+(data.type==='text'?data.text.length:data.rows.length);
  if(next<data.total){const more=el('button',tr('加载更多','Load more'),'reader-more');more.onclick=async()=>{more.disabled=true;try{await detailFields(root,path,ticket,next);more.remove();}catch(error){more.disabled=false;more.textContent=error.message;}};root.append(more);}
 }
 function readingText(root,value,cls='reader-copy'){
  if(value===null||value===undefined||value==='')return;
  root.append(el('p',typeof value==='string'?value:JSON.stringify(value),cls));
 }
 function readingLink(root,ref){
  const url=typeof ref==='string'?ref:ref?.url;
  try{const parsed=new URL(url);if(!['https:','http:'].includes(parsed.protocol))return false;
   const link=el('a',typeof ref==='object'?(ref.title||parsed.hostname):parsed.hostname,'reader-source');link.href=parsed.href;link.target='_blank';link.rel='noopener noreferrer';root.append(link);return true;
  }catch{return false;}
 }
 function readingValue(root,value,depth=0){
  if(value===null||value===undefined||depth>10)return;
  if(typeof value!=='object'){readingText(root,value);return;}
  if(Array.isArray(value)){
   if(value.every(v=>typeof v==='string')){const list=el('ul','','reader-list');value.forEach(v=>list.append(el('li',v)));root.append(list);}
   else value.forEach(v=>{const item=el('article','','reader-item');readingValue(item,v,depth+1);if(item.childNodes.length)root.append(item);});
   return;
  }
  // Storage wrappers have no place in the reading surface.
  for(const wrapper of ['data','profile','content'])if(value[wrapper]&&typeof value[wrapper]==='object'){readingValue(root,value[wrapper],depth+1);return;}
  const title=value.subject||value.title||value.theme||value.name;
  const meta=el('div','','reader-meta');
  for(const k of ['kind','cadence','activity','currentStage','status','role'])if(typeof value[k]==='string')meta.append(pill(fieldName(value[k])));
  for(const k of ['createdAt','updatedAt','updated','lastSeen','timestamp'])if(value[k]){meta.append(el('time',stamp(value[k])));break;}
  if(meta.children.length)root.append(meta);
  if(title)root.append(el('h4',title,'reader-subject'));
  const shown=new Set();
  for(const key of ['text','presentation','summary','hook','body','description','triggerHint','gain','condition','nextStep','reason']){
   const text=value[key];if(typeof text==='string'&&text&&!shown.has(text)){readingText(root,text);shown.add(text);}
  }
  if(typeof value.distinctSessions==='number'||typeof value.distinctDays==='number'){
   const parts=[];
   if(typeof value.distinctSessions==='number')parts.push(fieldName('distinctSessions')+': '+value.distinctSessions);
   if(typeof value.distinctDays==='number')parts.push(fieldName('distinctDays')+': '+value.distinctDays);
   if(value.projectScope)parts.push(fieldName('projectScope')+': '+value.projectScope);
   readingText(root,parts.join(' · '),'reader-context');
  }
  if(value.provenance){readingText(root,fieldName(value.provenance.kind),'reader-context');for(const k of ['sessionId','originalMessageId','path','sourceUpdatedAt','summaryTime'])if(value.provenance[k])readingText(root,fieldName(k)+': '+value.provenance[k],'reader-context');}
  if(value.quote)root.append(el('blockquote',value.quote,'reader-evidence'));
  if(value.url)readingLink(root,value);
  if(Array.isArray(value.evidence)&&value.evidence.length){const section=el('section','','reader-evidence-section');section.append(el('h5',tr('提取依据','Extraction evidence')));value.evidence.forEach(e=>{if(e?.quote)readingValue(section,e,depth+1);else if(typeof e==='string')section.append(el('blockquote',e,'reader-evidence'));});root.append(section);}
  const tagItems=[...(Array.isArray(value.keywords)?value.keywords:[]),...(Array.isArray(value.publicTerms)?value.publicTerms:[]),...(Array.isArray(value.toolsOrSkills)?value.toolsOrSkills:[])].filter(k=>typeof k==='string'&&k.trim());
  if(tagItems.length){const tags=el('div','','reader-keywords');[...new Set(tagItems)].forEach(k=>tags.append(pill(k)));root.append(tags);}
  const sections={action:['事项与当前状态','Work and current state'],observations:['会话中的发现','Conversation insights'],messages:['对话内容','Conversation'],facts:['事实与依据','Facts and evidence'],knowledge:['已有知识','Prior knowledge'],learningFocus:['关注的问题','Questions of interest'],preferences:['偏好','Preferences'],goals:['目标','Goals'],steps:['步骤','Steps'],plan:['计划','Plan'],task:['建议任务','Suggested task'],skillMeta:['公开技能信息','Public skill info'],editorialReview:['编辑质量审查','Editorial review'],references:['会话来源','Conversation sources'],externalReferences:['公开来源','Public sources'],sources:['来源','Sources'],rules:['偏好规则','Preference rules'],materials:['相关素材','Related material']};
  for(const [key,labels] of Object.entries(sections)){
   const child=value[key];if(!child||(typeof child==='object'&&!Object.keys(child).length))continue;
   const section=el('section','','reader-section');section.append(el('h5',tr(...labels)));
   readingValue(section,child,depth+1);root.append(section);
  }
  for(const key of ['source','project','cwd'])if(typeof value[key]==='string')readingText(root,fieldName(key)+': '+value[key],'reader-context');
 }
 async function openRecord(row){
  if(drawer.hidden){detailReturnFocus=document.activeElement;inertElements=[...document.body.children].filter(n=>n!==drawer&&n!==backdrop&&!n.inert);inertElements.forEach(n=>n.inert=true);}
  const ticket=++detailTicket,path=[...recordPath,row.key],dataset=selected.id;
  drawer.replaceChildren();drawer.hidden=false;backdrop.hidden=false;document.body.classList.add('reader-open');drawer.scrollTop=0;
  const head=el('header'),heading=el('div'),title=el('h3',row.view?.title||tr('记录内容','Record content'));title.id='reader-title';heading.append(el('small',datasetName(selected)),title);drawer.setAttribute('aria-labelledby','reader-title');
  const actions=el('div','','reader-actions'),index=page.rows.indexOf(row);
  for(const [delta,label] of [[-1,tr('上一条','Previous')],[1,tr('下一条','Next')]]){const b=el('button',label);b.disabled=!page.rows[index+delta];b.onclick=()=>openRecord(page.rows[index+delta]);actions.append(b);}
  const close=el('button',tr('关闭','Close'),'reader-close');close.onclick=closeRecord;actions.append(close);head.append(heading,actions);drawer.append(head);close.focus({preventScroll:true});
  const body=el('div',tr('正在读取内容…','Loading content…'),'detail-body');body.dataset.userContent='';drawer.append(body);
  try{
   const data=await api('/api/feed/pipeline',{dataset,path,reading:true});if(ticket!==detailTicket)return;
   body.replaceChildren();readingValue(body,data.record);const first=body.querySelector('.reader-subject');if(first?.textContent===title.textContent)first.remove();
   if(!body.children.length)body.append(el('p',tr('这份记录主要包含运行字段，可在下方查看完整数据。','This record contains runtime fields. Inspect the complete data below.')));
   if(data.truncated)body.append(el('p',tr('内容较长，这里展示部分内容。完整数据可在下方继续读取。','This is a preview of a long record. Continue reading the complete data below.'),'reader-limit'));
   const raw=el('details','','reader-raw'),summary=el('summary',tr('查看完整数据与技术字段','Inspect complete data and technical fields')),content=el('div');raw.append(summary,content);let loaded=false;
   raw.ontoggle=()=>{if(raw.open&&!loaded){loaded=true;content.textContent=tr('加载中…','Loading…');detailFields(content,path,ticket).catch(e=>{loaded=false;content.textContent=e.message;});}};body.append(raw);
  }catch(error){if(ticket!==detailTicket)return;body.replaceChildren(el('p',error.message));const retry=el('button',tr('重新读取','Try again'));retry.onclick=()=>openRecord(row);body.append(retry);}
 }
 function typedCards(root,kind){
  root.className='reading-list '+(kind==='session'?'session-list':'');
  for(const row of page.rows){
   const v=row.view||{},card=el('article','','reading-row');card.dataset.userContent='';
   const content=el('div','','reading-row-content'),heading=el('div','','reading-row-heading');
   const open=el('button',v.title||row.label,'record-title');open.onclick=()=>openRecord(row);heading.append(open);
   if(v.tags?.length){const tags=el('div','','data-tags');v.tags.slice(0,5).forEach(t=>tags.append(pill(fieldName(t))));heading.append(tags);}content.append(heading);
   if(v.text)content.append(el('p',v.text,'record-copy'));
   if(v.facts?.length){const list=el('ul','','record-facts');v.facts.slice(0,3).forEach(f=>list.append(el('li',f)));content.append(list);}
   if(v.quote)content.append(el('blockquote',v.quote,'record-quote'));
   const detail=el('button',tr('阅读详情','Read details'),'reading-row-action');detail.onclick=()=>openRecord(row);detail.setAttribute('aria-label',tr('阅读详情：','Read details: ')+(v.title||row.label));
   card.append(content,detail);root.append(card);
  }
 }
 function tableRows(root){
  root.className='data-table-wrap';const table=el('table','','data-table'),head=el('thead'),header=el('tr');[tr('记录','Record'),tr('状态 / 信号','Status / signal'),tr('时间','Time'),tr('指标','Metrics'),''].forEach(s=>header.append(el('th',s)));head.append(header);table.append(head);const body=el('tbody');
  for(const row of page.rows){const v=row.view||{},r=el('tr');r.dataset.userContent='';const title=el('td');title.append(el('strong',v.title||row.label));if(v.text)title.append(el('p',v.text));r.append(title);const state=el('td');const labels={completed:tr('已完成','Completed'),running:tr('运行中','Running'),queued:tr('排队中','Queued'),failed:tr('失败','Failed'),cancelled:tr('已取消','Cancelled'),saved:tr('已收藏','Saved'),selected:tr('已选择','Selected'),open:tr('待处理','Open'),done:tr('已完成','Done')};state.append(pill(labels[v.status]||v.status||v.channel||'—',/failed|error|cancelled/.test(v.status)?'warn':/completed|saved|done/.test(v.status)?'success':''));r.append(state,el('td',stamp(v.time)),el('td',Object.entries(v.stats||{}).map(([k,n])=>fieldName(k)+' '+n).join(' · ')||'—'));const action=el('td'),button=el('button','↗','text-action');button.setAttribute('aria-label',tr('查看详情：','View details: ')+row.label);button.onclick=()=>openRecord(row);action.append(button);r.append(action);body.append(r);}table.append(body);root.append(table);
 }
 function collections(root){root.className='collection-grid';for(const row of page.rows){const b=el('button','','collection-card');b.dataset.userContent='';b.append(el('span',row.type==='array'?'▤':'◈','collection-symbol'),el('strong',fieldName(row.label)),el('span',String(row.size??'—'),'collection-count'),el('small',tr('展开查看 →','Explore →')));b.onclick=()=>drill(row.key);root.append(b);}}
 function renderRecords(){
  const crumbs=$('cache-breadcrumbs');crumbs.replaceChildren();const atEntry=JSON.stringify(recordPath)===JSON.stringify(rawMode?[]:(selected.entryPath||[]));crumbs.hidden=atEntry;[tr('全部数据','All data'),...recordPath.map(String)].forEach((text,index)=>{const button=el('button',text.length>28?text.slice(0,25)+'…':fieldName(text));button.title=text;button.onclick=()=>{recordPath=recordPath.slice(0,index);offset=0;query='';$('cache-query').value='';read();};crumbs.append(button);});
  $('cache-search').hidden=page.type==='text';const root=$('cache-records');root.replaceChildren();
  if(page.type==='text'){root.className='reading-surface';const text=el('pre',page.text,'cache-text');text.dataset.userContent='';root.append(text);}
  else if(!page.rows.length){root.className='empty-state';root.append(el('strong',tr('这里还没有记录','No records here yet')),el('p',query?tr('试试其他关键词。','Try another search.'):tr('这个阶段有新的结果后，会显示在这里。','Results will appear here when this stage produces them.')));}
  else if(rawMode||page.rows.some(r=>r.type==='value'))rawRows(root);
  else if(page.rows.some(r=>['task','event','metric'].includes(r.view?.kind)))tableRows(root);
  else if(page.rows.some(r=>['article','card','profile','insight','session'].includes(r.view?.kind)))typedCards(root,page.rows[0].view?.kind);
  else collections(root);
  $('cache-page').textContent=(page.total?offset+1:0)+'–'+Math.min(offset+page.limit,page.total)+' / '+page.total+(page.type==='text'?tr(' 字符',' characters'):tr(' 条',' records'));$('cache-prev').disabled=offset===0;$('cache-next').disabled=offset+page.limit>=page.total;
 }
 $('cache-search').onsubmit=event=>{event.preventDefault();query=$('cache-query').value.trim();offset=0;read();};
 $('cache-prev').onclick=()=>{offset=Math.max(0,offset-page.limit);read();};$('cache-next').onclick=()=>{offset+=page.limit;read();};$('show-empty').onchange=renderDatasets;
 async function loadPipeline(event){const button=$('pipeline-refresh');button.disabled=true;try{
  const force=Boolean(event);
  const [cfg,nextSnap]=await Promise.all([
   window.tideFetchConfig?window.tideFetchConfig(force):api('/api/config'),
   api('/api/feed/pipeline',selected?{}:{bootstrapStage:stage})
  ]);
  language=cfg.language.language;
  $('overview-language').textContent=tr('推荐语言：','Recommendation language: ')+(language==='en'?'English':'中文');
  snapshot=nextSnap;
  const live=window.tideLiveState?.();
  if(live?.at){liveJobs=live.jobs;stock=live.status;liveAt=live.at;}
  document.querySelectorAll('[data-view]').forEach(b=>b.textContent=b.dataset.view==='true'?tr('数据结构','Data structure'):tr('阅读视图','Reading view'));
  if(selected)selected=snapshot.datasets.find(x=>x.id===selected.id)||null;
  navigate(location.hash.slice(1));
  if(!selected&&snapshot.initialDataset&&snapshot.initialPage){
   const firstItem=snapshot.datasets.find(x=>x.id===snapshot.initialDataset);
   if(firstItem){
    selected=firstItem;recordPath=rawMode?[]:(firstItem.entryPath||[]);offset=0;query='';$('cache-query').value='';
    renderOverview();renderDatasets();applyDatasetHeader(firstItem);page=snapshot.initialPage;renderRecords();$('cache-notice').textContent='';
   }else{renderOverview();renderDatasets();selectFirst();}
  }else{
   renderOverview();renderDatasets();if(selected)await read();else selectFirst();
  }
  if(!live?.at)window.tideRefreshJobs?.();
 }catch(error){$('cache-notice').textContent=error.message;}finally{button.disabled=false;}}
 function selectFirst(){const rows=moduleRows().filter(x=>x.status==='ready'&&x.count>0&&resultInfo(x));
  const order=Object.keys(resultKinds);rows.sort((a,b)=>order.indexOf(datasetKey(a))-order.indexOf(datasetKey(b)));
  if(rows.length)chooseDataset(rows[0]);
 }
 function setDisclosure(buttonId,panelId,open){$(buttonId).setAttribute('aria-expanded',String(open));$(panelId).hidden=!open;}
 for(const [buttonId,panelId] of [['technical-toggle','technical-datasets'],['dataset-info-toggle','record-technical'],['browse-help-toggle','browse-help']])$(buttonId).onclick=()=>setDisclosure(buttonId,panelId,$(panelId).hidden);
 const toolbar=el('div','','view-switch');for(const [raw,label] of [[false,'阅读视图'],[true,'数据结构']]){const b=el('button',label);b.dataset.view=String(raw);b.setAttribute('aria-pressed',String(raw===rawMode));b.onclick=()=>{rawMode=raw;toolbar.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.view===String(raw))));if(selected){recordPath=raw?[]:(selected.entryPath||[]);offset=0;query='';$('cache-query').value='';read();}};toolbar.append(b);}$('record-technical').append(toolbar);
 $('pipeline-refresh').onclick=loadPipeline;window.addEventListener('tide-language-change',loadPipeline);loadPipeline();
})();
