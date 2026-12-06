'use strict';
let config, catalog=[], dashboardLanguage="zh-CN", dashboardMixer={items:[],preferences:{prefer:[],less:[],exclude:[]}};
const form=document.querySelector('#config'), message=document.querySelector('#message');
async function api(path,body){const response=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json','X-Tide-Local':'1','X-Tide-Locale':navigator.language},...(body===undefined?{}:{body:JSON.stringify(body)})});const data=await response.json();if(!response.ok)throw Error(data.error||'操作失败');return data;}
function report(error){message.textContent=error.message||String(error);}
function lines(value){return value.split('\n').map(x=>x.trim()).filter(Boolean);}
function syncPreferenceFields(prefs){
 for(const [effect,name] of [['prefer','preferencePrefer'],['less','preferenceLess'],['exclude','preferenceExclude']]){
  if(form.elements[name])form.elements[name].value=(prefs?.[effect]||[]).join('\n');
 }
}
function renderDashboardMixer(){
 const root=document.querySelector('#dashboard-interest-mixer');
 if(!root)return;
 root.replaceChildren();
 const items=dashboardMixer?.items||[];
 if(!items.length)return;
 const heading=node('small',words('兴趣调音台（从近期会话提炼，点击即保存，零模型调用）','Interest Mixer (extracted from recent sessions, one-click save, zero model calls)'),'dashboard-mixer-label');
 const list=node('div','','dashboard-mixer-tags');
 for(const item of items){
  const chip=node('div','','dashboard-mixer-chip is-'+(item.state||'neutral'));
  const label=node('span',item.text+(item.supportCount>=2?` ×${item.supportCount}`:''),'dashboard-mixer-subject');
  label.dataset.userContent='';
  const actions=node('span','','dashboard-mixer-actions');
  for(const [eff,zh,en] of [['prefer','多推','More'],['less','少推','Less'],['exclude','屏蔽','Mute']]){
   const btn=node('button',words(zh,en),'dashboard-mixer-btn '+eff+(item.state===eff?' is-on':''));
   btn.type='button';
   btn.setAttribute('aria-pressed',String(item.state===eff));
   btn.onclick=async()=>{
    btn.disabled=true;
    try{
     const next=item.state===eff?'neutral':eff;
     const updated=await api('/api/preferences',{text:item.text,effect:next});
     config=updated.settings;
     dashboardMixer=updated.interestMixer||dashboardMixer;
     syncPreferenceFields(config.recommendationPreferences);
     renderDashboardMixer();
     message.textContent=words('已更新推荐偏好','Recommendation preference updated');
    }catch(e){report(e);btn.disabled=false;}
   };
   actions.append(btn);
  }
  chip.append(label,actions);
  list.append(chip);
 }
 root.append(heading,list);
}
let sourcesLoaded=false, sourcesPending=null;
async function ensureSourcesLoaded(force=false){
 if(sourcesLoaded&&!force)return;
 if(sourcesPending&&!force)return sourcesPending;
 sourcesPending=(async()=>{
  try{
   const sources=await api('/api/sources');
   catalog=sources.catalog;
   renderSourceDetails(sources);
   const root=document.querySelector('#catalog');root.replaceChildren();
   for(const source of catalog){const label=document.createElement('label');const input=document.createElement('input');input.type='checkbox';input.name='feeds';input.value=source.id;input.checked=source.enabled;input.setAttribute('form','config');label.append(input,document.createTextNode(source.name+' · '+source.category));root.append(label);}
   sourcesLoaded=true;
  }finally{sourcesPending=null;}
 })();
 return sourcesPending;
}
window.tideEnsureSources=ensureSourcesLoaded;
async function load(event){try{const force=Boolean(event);const loaded=await (window.tideFetchConfig?window.tideFetchConfig(force):api('/api/config'));config=loaded.settings;dashboardMixer=loaded.interestMixer||dashboardMixer;setDashboardLanguage(loaded.language.language);for(const [key,value] of Object.entries(config.defaults)){const field=form.elements.namedItem(key);if(key==='types'){form.querySelectorAll('[name=types]').forEach(x=>x.checked=value.includes(x.value));}else if(field)field.value=Array.isArray(value)?value.join('\n'):value;}syncPreferenceFields(config.recommendationPreferences);renderDashboardMixer();for(const key of ['external','socialSearch','siteMining','autoGenerate'])form.elements[key].checked=config[key];form.elements.dailyLimit.value=config.dailyLimit??'';form.elements.searchModel.value=config.searchModel;form.elements.searchConcurrency.value=config.searchConcurrency;form.elements.excludedProjects.value=config.excludedProjects.join('\n');form.querySelectorAll('[name=sources]').forEach(x=>x.checked=config.sources.includes(x.value));loadAdvancedSettings();message.textContent='';window.tideSettingsSaved?.();const tasks=[refreshJobs()];if(!document.querySelector('#settings-pane').hidden)tasks.push(ensureSourcesLoaded(force));if(!document.querySelector('#history-pane').hidden)tasks.push(refreshHistory());await Promise.all(tasks);}catch(e){report(e);}}
let historyTab='cards', historySnapshot={cards:[],todos:[]}, historySignature='', historyPending=null;
async function refreshHistory(){
 if(historyPending)return historyPending;
 historyPending=(async()=>{try{
  const history=await api('/api/feed/history',{limit:100});
  const signature=JSON.stringify([dashboardLanguage,history.cards,history.todos,history.behavior?.events,history.behavior?.candidates]);
  if(signature!==historySignature){historySignature=signature;historySnapshot=history;renderBehavior(history.behavior);renderHistory();}
 }catch(error){report(error);}finally{historyPending=null;}})();
 return historyPending;
}
async function refresh(){await Promise.all([refreshHistory(),refreshJobs()]);}
function renderHistory(){
 const target=document.querySelector('#history');
 target.replaceChildren();
 const tabs=node('div','','history-tabs');tabs.setAttribute('role','tablist');
 for(const [key,zh,en] of [['cards','推荐历史','Recommendations'],['todos','待办事项','Todos']]){
  const button=node('button',words(zh,en)+' · '+historySnapshot[key].length,historyTab===key?'selected':'');button.type='button';button.setAttribute('role','tab');button.setAttribute('aria-selected',String(historyTab===key));button.onclick=()=>{historyTab=key;renderHistory();};tabs.append(button);
 }target.append(tabs);
 const list=node('div','','history-list');target.append(list);
 const labels={in_progress:['进行中','In progress'],open:['待处理','Open'],waiting:['等待条件','Waiting'],done:['已完成','Done'],completed:['已完成','Done'],snoozed:['稍后','Later'],later:['稍后','Later'],cancelled:['已取消','Cancelled'],superseded:['已被替代','Superseded'],cancel:['已取消','Cancelled'],saved:['已收藏','Saved'],liked:['已收藏','Saved'],known:['已了解','Known'],dismissed:['已忽略','Dismissed']};
 for(const card of historySnapshot[historyTab]){
  const row=node('article','','history-row'),content=node('div','','history-content'),heading=node('div','','history-heading');row.dataset.cardId=card.id;
  const title=node('strong',card.title);title.dataset.userContent='';
  const value=card.status||card.feedback||(card.deferred?'later':''), label=labels[value];const fallbackZh=card.deliveredAt?'Skill 已交付':card.webShownAt?'网页已浏览':'待展示', fallbackEn=card.deliveredAt?'Delivered via Skill':card.webShownAt?'Viewed on Web':'Ready';const state=node('span',label?words(...label):words(fallbackZh,fallbackEn),'history-state');heading.append(title,state);content.append(heading);
  const text=node('p',card.summary||card.hook||'', 'history-copy');text.dataset.userContent='';if(text.textContent)content.append(text);row.append(content);
  const actions=node('div','','history-actions');const isTodo=historyTab==='todos';
  const options=isTodo?(['done','completed','cancelled','cancel','superseded'].includes(card.status)?[['resume','恢复','Resume']]:[['done','完成','Done'],...(card.status==='snoozed'?[['resume','恢复','Resume']]:[['later','稍后','Later']]),['cancel','取消','Cancel']]):[...(card.feedback==='saved'?[]:[['liked','收藏','Save']]),card.deferred?['resume','恢复','Resume']:['later','稍后','Later'],...(card.feedback?[['clear','清除评价','Clear feedback']]:[])];
  for(const [value,zh,en] of options){const button=node('button',words(zh,en));button.type='button';button.onclick=async()=>{button.disabled=true;try{await api('/api/feed/feedback',{id:card.id,value});await refresh();message.textContent=words('已更新','Updated');}catch(e){report(e);button.disabled=false;}};actions.append(button);}row.append(actions);list.append(row);
 }if(!historySnapshot[historyTab].length)list.append(node('p',words('暂无记录','No records yet'),'empty-state'));
}
function intField(raw,fallback){const s=String(raw??'').trim();if(!s)return fallback;const n=Number(s);return Number.isFinite(n)?Math.trunc(n):fallback;}
form.addEventListener('submit',async event=>{event.preventDefault();await ensureSourcesLoaded();const data=new FormData(form);const dailyRaw=String(data.get('dailyLimit')??'').trim();const patch={...advancedPatch(data),searchModel:data.get('searchModel').trim(),searchConcurrency:intField(data.get('searchConcurrency'),config.searchConcurrency),recommendationPreferences:{prefer:lines(data.get('preferencePrefer')),less:lines(data.get('preferenceLess')),exclude:lines(data.get('preferenceExclude'))},defaults:{count:intField(data.get('count'),config.defaults.count),types:data.getAll('types'),topics:lines(data.get('topics')),excludeTopics:lines(data.get('excludeTopics')),language:data.get('language'),history:data.get('history'),project:data.get('project').trim()},sources:data.getAll('sources'),excludedProjects:lines(data.get('excludedProjects')),dailyLimit:dailyRaw===''?null:intField(dailyRaw,config.dailyLimit),disabledFeeds:[...new Set([...config.disabledFeeds.filter(id=>!catalog.some(s=>s.id===id)),...catalog.filter(s=>!data.getAll('feeds').includes(s.id)).map(s=>s.id)])],expectedRevision:config.revision};for(const key of ['external','socialSearch','siteMining','autoGenerate'])patch[key]=data.has(key);if(JSON.stringify(patch.sources)!==JSON.stringify(config.sources)||JSON.stringify(patch.excludedProjects)!==JSON.stringify(config.excludedProjects))patch.selectedIds=null;try{const savedResult=await api('/api/config',patch);config=savedResult.settings;dashboardMixer=savedResult.interestMixer||dashboardMixer;renderDashboardMixer();message.textContent=words('已保存，Skill、CLI 和网页的下一次请求均使用新默认值','Saved. Subsequent Skill, CLI and Web requests will use the new defaults.');window.tideSettingsSaved?.();await window.tideI18n?.refresh(true);await refresh();}catch(e){const conflict=e.message.includes('版本')||/changed elsewhere|revision/i.test(e.message);report(conflict?Error(words('其他入口已修改设置，请重新读取后再保存。你的表单仍保留。','Settings changed elsewhere. Reload before saving; your current form edits are still preserved.')):e);}});
document.querySelector('#reload').onclick=()=>load(true);document.querySelector('#refresh').onclick=refresh;document.querySelector('#refill').onclick=async()=>{try{await api('/api/feed/refill',{request:{}});await refreshJobs();message.textContent=words('已启动后台准备','Background preparation started');}catch(e){report(e);}};load();

window.addEventListener("tide-language-change",()=>{setDashboardLanguage(window.tideI18n.language);load(true);});

let jobSnapshot={active:[],history:[]}, lastStatus=null, lastJobsAt=0, jobsBusy=false, jobsQueued=false;
window.tideLiveState=()=>({jobs:jobSnapshot,status:lastStatus,at:lastJobsAt});
function setDashboardLanguage(language){dashboardLanguage=language;window.tideRenderSettingsNavigation?.();}
function words(zh,en){return dashboardLanguage==='en'?en:zh;}
function node(tag,text,cls){const el=document.createElement(tag);el.textContent=text;if(cls)el.className=cls;return el;}
function renderStock(status){const root=document.querySelector('#status');root.replaceChildren(node('strong',words('当前范围待读推荐：','Recommendations ready in current scope: ')+status.available),node('span',words(' · 准备目标：',' · Preparation target: ')+status.capacity));if(status.inventory){const i=status.inventory;root.append(node('div',words('本范围：累计生成 ','Current scope: generated ')+i.generated+words(' · Skill 已交付 ',' · Delivered via Skill ')+i.consumed+words(' · 待交付 ',' · Ready to deliver ')+i.eligibleStored));}}
function jobRow(job,active){
 const row=node('article','','job-card');row.dataset.jobId=job.id;row.dataset.userContent='';
 const states={queued:words('排队中','Queued'),running:words('运行中','Running'),completed:words('已完成','Completed'),partial:words('部分完成','Partial'),failed:words('失败','Failed'),cancelled:words('已停止','Stopped')};
 const stages={preparing:words('准备材料','Preparing sources'),generating:words('生成推荐','Generating recommendations'),analyzing:words('核对会话待办','Checking unfinished work')};
 const heading=node('div','','job-heading');heading.append(node('strong',job.kind==='refill'?(job.refreshOnly?words('兴趣更新','Interest refresh'):words('推荐准备','Recommendation preparation')):words('待办更新','Todo refresh')),node('span',(job.kind==='refill'?window.tideRunFlow?.outcome(job,dashboardLanguage).state:null)||states[job.status]||job.status,'job-state '+job.status));row.append(heading);
 row.append(node('p',job.history==='off'?words('不读取历史会话','Without session history'):job.history==='all'?words('所有已允许项目','All allowed projects'):job.project||words('当前项目','Current project')));
 const date=value=>value?new Date(value*1000).toLocaleString():words('尚未开始','Not started');
 row.append(node('small',words('创建：','Created: ')+date(job.createdAt)+' · '+words('耗时：','Duration: ')+job.durationSeconds+'s'));
 if(job.finishedAt)row.append(node('small',words('结束：','Finished: ')+date(job.finishedAt)));
 if(active&&job.stage)row.append(node('p',stages[job.stage]||states[job.status]));
 if(job.kind==='refill')row.append(node('p',words('本次已生成 ','Generated this run: ')+(job.generated||0)+words(' 张 · 准备目标 ',' cards · Preparation target: ')+(job.target??'—')+words(' 张 · 已开始轮数 ',' cards · Waves started: ')+(job.waves||0)));
 else row.append(node('p',words('已接受事项变更：','Accepted item changes: ')+(job.accepted??'—')+words(' · 模型调用：',' · Model calls: ')+(job.modelCalls??'—')));
 const explanation=job.kind==='refill'?window.tideRunFlow?.outcome(job,dashboardLanguage).detail:job.error;
 if(explanation)row.append(node('p',explanation,job.status==='completed'?'':'job-error'));
 const detail=document.createElement('details');detail.append(node('summary',words('执行详情','Execution details')),node('pre',JSON.stringify(job,null,2)));row.append(detail);
 if(active){const stop=node('button',words('停止任务','Stop task'));stop.onclick=async()=>{stop.disabled=true;try{await api('/api/feed/jobs/cancel',{id:job.id});await refreshJobs();}catch(error){report(error);stop.disabled=false;}};row.append(stop);}
 return row;
}
function renderJobs(){const opened=new Set([...document.querySelectorAll('.job-card')].filter(row=>row.querySelector('details')?.open).map(row=>row.dataset.jobId));for(const [id,rows,active] of [['active-jobs',jobSnapshot.active,true],['job-history',jobSnapshot.history,false]]){const root=document.getElementById(id);const filter=document.querySelector('#job-filter').value;const visible=rows.filter(row=>active||filter==='all'||row.status===filter);root.replaceChildren(...visible.map(row=>{const el=jobRow(row,active);if(opened.has(row.id))el.querySelector('details').open=true;return el;}));if(!visible.length)root.append(node('p',active?words('当前没有运行中的任务','No jobs are running'):words('暂无匹配的执行记录','No matching runs')));}}
async function refreshJobs(){if(jobsBusy){jobsQueued=true;return;}jobsBusy=true;try{const wantLimit=document.querySelector('#jobs-panel').hidden?25:100;const [jobs,status]=await Promise.all([api('/api/feed/jobs',{limit:wantLimit}),api('/api/feed/status',{request:{}})]);jobSnapshot=jobs;lastStatus=status;lastJobsAt=Date.now();renderStock(status);if(!document.querySelector('#jobs-panel').hidden){renderJobs();window.tideRunFlow?.render(jobs,dashboardLanguage);}document.querySelector('#jobs-updated').textContent=words('最近更新：','Last updated: ')+new Date().toLocaleTimeString();window.dispatchEvent(new CustomEvent('tide-jobs-updated',{detail:{jobs,status,at:lastJobsAt}}));}catch(error){window.tideRunFlow?.stale();document.querySelector('#jobs-updated').textContent=words('任务状态刷新失败：','Could not refresh jobs: ')+error.message;}finally{jobsBusy=false;if(jobsQueued){jobsQueued=false;refreshJobs();}}}
window.tideRefreshJobs=refreshJobs;
window.tideOpenJobs=()=>{if(lastJobsAt){renderJobs();window.tideRunFlow?.render(jobSnapshot,dashboardLanguage);}refreshJobs();};
document.querySelector('#job-filter').onchange=renderJobs;
function refreshVisible(){if(document.hidden)return;dashboardLanguage=window.tideI18n?.language||dashboardLanguage;refreshJobs();if(!document.querySelector('#history-pane').hidden)refreshHistory();}
setInterval(refreshVisible,5000);
document.addEventListener('visibilitychange',refreshVisible);
window.addEventListener('focus',refreshVisible);

function renderBehavior(data){
 const root=document.querySelector('#behavior-feedback'),opened=[...root.children].map(el=>el.open);root.replaceChildren();if(!data)return;
 const explanation=node('details','','feedback-explanation');explanation.open=!!opened[0];explanation.append(node('summary',words('权重如何影响推荐','How ranking works')),node('p',words('除显式收藏/忽略外，Tide 还会根据你在会话中的选卡与追问自动记录反馈信号；行为信号只调整排序，不屏蔽内容。总加减分最多 ±0.15，30 天衰减一半；每五个位置保留一个原排序探索位。明确偏好与跨会话画像优先。','Alongside explicit feedback, Tide tracks your card selections and follow-ups in conversations. Behavior only adjusts ranking, never eligibility, capped at ±0.15 with a 30-day half-life; one in five positions preserves baseline exploration. Explicit preferences and cross-session synthesis take priority.')));root.append(explanation);
 const score=n=>(n>=0?'+':'')+Number(n||0).toFixed(4);
 const events=node('details','','feedback-block');events.open=!!opened[1];events.append(node('summary',words('反馈历史','Feedback history')+' · '+data.events.length));
 for(const e of data.events){const row=node('div','','record');row.dataset.userContent='';row.append(node('strong',e.title),node('p',`${new Date(e.at*1000).toLocaleString()} · ${e.channel}: ${e.before||'—'} → ${e.value||'—'}`),node('small',words('该卡信号变化：','Card signal change: ')+score(e.beforeSignal)+' → '+score(e.afterSignal)));events.append(row);}root.append(events);
 const weights=node('details','','feedback-block');weights.open=!!opened[2];weights.append(node('summary',words('待读推荐的行为加减分','Current recommendation adjustments')+' · '+data.candidates.length));
 const table=node('table','','weight-table'),head=node('thead'),header=node('tr');
 for(const title of [words('推荐','Recommendation'),words('总分','Total'),words('主题','Topic'),words('类型','Type'),words('来源','Source')])header.append(node('th',title));head.append(header);table.append(head);const body=node('tbody');
 for(const c of data.candidates){const row=node('tr'),title=node('td',c.title);title.dataset.userContent='';row.append(title);for(const value of [c.score,c.parts.topic,c.parts.type,c.parts.source])row.append(node('td',score(value)));body.append(row);}table.append(body);weights.append(table);root.append(weights);
}

const cacheChoices=[...document.querySelectorAll('[data-cache-group]')], cacheAll=document.querySelector('#cache-all');
function updateCacheSelection(){const count=cacheChoices.filter(el=>el.checked).length;cacheAll.checked=count===cacheChoices.length;cacheAll.indeterminate=count>0&&count<cacheChoices.length;document.querySelector('#clear-cache').disabled=!count;}
cacheAll.onchange=()=>{cacheChoices.forEach(el=>el.checked=cacheAll.checked);updateCacheSelection();};
cacheChoices.forEach(el=>el.onchange=updateCacheSelection);
document.querySelector('#clear-cache').addEventListener('click',async()=>{
 const button=document.querySelector('#clear-cache'),status=document.querySelector('#cache-clear-status');
 const groups=cacheChoices.filter(el=>el.checked).map(el=>el.dataset.cacheGroup);
 if(!groups.length)return;
 button.disabled=true;
 try{
  const plan=await api('/api/cache');
  const english=dashboardLanguage==='en';
  const selected=cacheChoices.filter(el=>el.checked).map(el=>el.parentElement.querySelector('strong').textContent);
  const warning=english?plan.warning:'将永久删除所选 Tide 数据并停止后台任务，不创建恢复备份。选择“推荐与互动记录”会删除收藏、待办和反馈；选择“运行记录”会删除用量计数和旧缓存备份。原始会话、项目文件、配置和已生成的产物保留。下次推荐可能需要重新准备并消耗模型额度。';
  if(!window.confirm(warning+'\n\n'+selected.join(' · ')+'\n\n'+(english?'Continue?':'确认清理？'))){status.textContent=english?'Cancelled. Nothing was cleared.':'已取消，未清理缓存。';return;}
  status.textContent=english?'Stopping work and clearing selected data…':'正在停止任务并清理所选数据…';
  await api('/api/cache/clear',{confirmation:plan.confirmation,groups});
  status.textContent=english?'Selected data cleared. Automatic preparation is paused.':'所选数据已清理，自动准备已暂停。';
  await refresh();
  document.querySelector('#pipeline-refresh').click();
 }catch(error){status.textContent=error.message;}finally{updateCacheSelection();}
});

function loadAdvancedSettings(){
 for(const key of ['provider','model','reasoningEffort','baseUrl','keyEnv','codexExecutable','traexExecutable'])form.elements[key].value=config[key];
 for(const key of ['remoteSessions','structuredOutput','apiReasoningEffort'])form.elements[key].checked=config[key];
 form.elements.remoteHosts.value=(config.remoteHosts||[]).join('\n');
 for(const key of ['apiTokenParameter','apiMaxTokens'])form.elements[key].value=config[key];
 for(const [key,value] of Object.entries(config.generation))form.elements[key].value=value;
 toggleApiSettings();
}
function toggleApiSettings(){
 const isApi=form.elements.provider.value==='api',label=form.elements.provider.value==='traex'?'TraeX':'Codex',defaultModel=label==='Codex'?'gpt-6-luna':words('TraeX 配置中的模型','the TraeX-configured model');
 document.querySelector('#dashboard-api-settings').hidden=!isApi;
 document.querySelector('#dashboard-cli-settings').hidden=isApi;
 form.elements.model.required=isApi;
 form.elements.model.placeholder=isApi?words('填写 API 模型名称','Enter an API model name'):words(`留空使用 ${defaultModel}`,`Leave blank to use ${defaultModel}`);
 document.querySelector('#provider-capabilities').textContent=isApi?words('API 模式支持生成、RSS 和免 Key 素材接口；CLI 网页搜索不可用。','API mode supports generation, RSS and keyless source APIs. CLI web search is unavailable.'):words(`留空模型名使用 ${defaultModel}；登录成功不保证该模型可用。`,`Leave the model blank to use ${defaultModel}. Login does not verify model access.`);
}
form.elements.provider.addEventListener('change',toggleApiSettings);
function advancedPatch(data){return {onboarded:true,apiReasoningEffort:data.has('apiReasoningEffort'),apiTokenParameter:data.get('apiTokenParameter'),apiMaxTokens:intField(data.get('apiMaxTokens'),config.apiMaxTokens),generation:{stockTarget:intField(data.get('stockTarget'),config.generation.stockTarget),maxWaves:intField(data.get('maxWaves'),config.generation.maxWaves),maxCallsPerJob:intField(data.get('maxCallsPerJob'),config.generation.maxCallsPerJob)},provider:data.get('provider'),codexExecutable:data.get('codexExecutable').trim(),traexExecutable:data.get('traexExecutable').trim(),model:data.get('model').trim(),reasoningEffort:data.get('reasoningEffort'),baseUrl:data.get('baseUrl').trim(),keyEnv:data.get('keyEnv').trim(),remoteHosts:lines(data.get('remoteHosts')),remoteSessions:data.has('remoteSessions'),structuredOutput:data.has('structuredOutput')};}
document.querySelector('#inspect-clients').onclick=async()=>{
 const status=document.querySelector('#client-status'),root=document.querySelector('#client-details');
 status.textContent=words('正在检测来源与模型接入…','Checking sources and model access…');
 try{const data=await api('/api/setup');root.replaceChildren();
  const detection=data.detection||{};
  status.textContent=[['codex','Codex'],['traex','TraeX']].map(([key,label])=>detection[key+'LoggedIn']?words(`${label} 已登录`,`${label} is signed in`):detection[key+'Installed']?words(`${label} 已安装，尚未登录`,`${label} is installed; sign in required`):words(`未检测到 ${label} CLI`,`${label} CLI not detected`)).join(' · ');
  for(const row of data.providers||[])root.append(node('p',[row.source,row.hostName||words('本机','Local'),row.status||'',row.found??0].join(' · ')));
  const suggestions=node('div','','settings-suggestions');
  for(const project of data.projects||[]){const button=node('button',words('排除：','Exclude: ')+project.name);button.type='button';button.onclick=()=>{form.elements.excludedProjects.value=[...new Set([...lines(form.elements.excludedProjects.value),project.id])].join('\n');};suggestions.append(button);}root.append(suggestions);
 }catch(error){status.textContent=error.message;}
};
function renderSourceDetails(data){
 const root=document.querySelector('#dashboard-discovered');root.replaceChildren();
 const feeds=data.discoveredSources?.feeds||[];
 if(!feeds.length)root.append(node('p',words('暂无发现的网站','No discovered sites yet')));
 for(const feed of feeds){const row=node('div','','source-setting-row');const label=document.createElement('label'),toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=feed.enabled;label.append(toggle,document.createTextNode(feed.title||feed.host));label.dataset.userContent='';const remove=node('button',words('移除','Remove'));remove.type='button';
  async function change(action){toggle.disabled=remove.disabled=true;try{const result=await api('/api/sources/discovered',{domain:feed.domain,action});config.revision=result.settings.revision;renderSourceDetails(result);}catch(error){report(error);toggle.checked=feed.enabled;toggle.disabled=remove.disabled=false;}}
  toggle.onchange=()=>change(toggle.checked?'enable':'disable');remove.onclick=()=>change('remove');row.append(label,node('small',`${feed.host} · ${feed.mentions||0} / ${feed.sessions||0}`),remove);root.append(row);
 }
 const stats=document.querySelector('#dashboard-source-stats');stats.replaceChildren();
 const rows=data.sourceStats||[];if(!rows.length){stats.append(node('p',words('生成后开始累计','Statistics appear after generation')));return;}
 const columns=[['source','来源','Source'],['pool','入池','Collected'],['planned','规划','Planned'],['accepted','成卡','Cards'],['opened','打开','Opened'],['handedOff','交给客户端','Handoffs'],['engaged','追问','Engaged'],['useful','有用','Useful'],['notUseful','没用','Not useful'],['effectiveness','有效度','Effectiveness']];
 const table=document.createElement('table'),head=document.createElement('thead'),body=document.createElement('tbody'),tr=document.createElement('tr');
 function draw(key){body.replaceChildren();for(const r of [...rows].sort((a,b)=>key==='source'?a.source.localeCompare(b.source):(b[key]||0)-(a[key]||0))){const line=document.createElement('tr');for(const [field] of columns)line.append(node('td',field==='effectiveness'?Number(r[field]||0).toFixed(2):String(r[field]??0)));line.dataset.userContent='';body.append(line);}}
 for(const [key,zh,en] of columns){const th=document.createElement('th'),button=node('button',words(zh,en));button.type='button';button.onclick=()=>draw(key);th.append(button);tr.append(th);}head.append(tr);table.append(head,body);draw('effectiveness');stats.append(table);
}

async function checkReadiness(connect){const target=document.querySelector('#doctor-result');target.textContent=words('正在检查…','Checking…');try{const r=await api('/api/feed/doctor',{connect});target.textContent=JSON.stringify(r,null,2);}catch(error){target.textContent=error.message;}}
document.querySelector('#doctor-offline').onclick=()=>checkReadiness(false);
document.querySelector('#doctor-connect').onclick=()=>checkReadiness(true);
document.querySelector('#light-profile').onclick=()=>{for(const [k,v] of Object.entries({stockTarget:5,maxWaves:2,maxCallsPerJob:40,dailyLimit:4}))form.elements[k].value=v;form.dispatchEvent(new Event('change',{bubbles:true}));message.textContent=words('轻量预算已填入；保存后生效。','Light budgets filled in; save to apply.');};
document.querySelector('#export-diagnostics').onclick=async()=>{try{const data=await api('/api/diagnostics');const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='tide-diagnostics.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(error){report(error);}};

// Organize the existing form without changing any settings or adding setup steps.
(() => {
 const pane=document.querySelector('#settings-pane'),base=[...form.children].filter(n=>n.tagName==='SECTION'),advanced=document.querySelector('#advanced-settings'),extra=[...advanced.children].filter(n=>n.tagName==='SECTION'),sources=pane.querySelector(':scope > section');
 const groups=[['recommendations','推荐与偏好','Recommendations',[base[0],base[1]]],['sources','会话与公开来源','Sessions & sources',[base[2],extra[0],sources]],['model','模型与预算','Model & budgets',[extra[1],extra[2]]],['data','缓存与诊断','Cache & diagnostics',[extra[3],extra[4]]]];
 let current='recommendations',dirty=false;
 pane.classList.add('settings-organized');advanced.open=true;
 const nav=node('nav','','settings-nav');nav.setAttribute('aria-label',words('设置分类','Settings categories'));pane.prepend(nav);
 const actions=form.querySelector('.actions'),state=node('span','','settings-save-state');state.setAttribute('role','status');actions.prepend(state);actions.querySelector('[type=submit]').setAttribute('form','config');pane.append(actions);
 function select(id){current=id;for(const [key,,,sections] of groups)sections.filter(Boolean).forEach(s=>s.hidden=key!==id);for(const button of nav.children){const active=button.dataset.settings===id;button.setAttribute('aria-pressed',String(active));button.classList.toggle('selected',active);}}
 function renderDirty(){state.textContent=dirty?words('有未保存的修改','Unsaved changes'):words('设置已保存','Settings saved');}
 function render(){nav.setAttribute('aria-label',words('设置分类','Settings categories'));nav.replaceChildren();for(const [id,zh,en] of groups){const b=node('button',words(zh,en));b.type='button';b.dataset.settings=id;b.onclick=()=>select(id);nav.append(b);}select(current);renderDirty();}
 form.addEventListener('input',()=>{if(!dirty){dirty=true;renderDirty();}});form.addEventListener('change',()=>{if(!dirty){dirty=true;renderDirty();}});
 pane.addEventListener('invalid',event=>{const group=groups.find(g=>g[3].some(section=>section?.contains(event.target)));if(group)select(group[0]);},true);
 window.tideRenderSettingsNavigation=render;
 window.tideSettingsSaved=()=>{dirty=false;renderDirty();};
 render();
})();
