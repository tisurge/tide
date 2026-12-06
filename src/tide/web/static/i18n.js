'use strict';
// Translate only interface text. Recommendation and session content stays intact.
window.tideI18n={language:navigator.language.toLowerCase().startsWith('zh')?'zh-CN':'en',catalog:{},info:null};
(() => {
 const state=window.tideI18n, originals=new WeakMap(), attributes=new WeakMap();
 let pending=false, keys=[];
 const skip='script,style,textarea,pre,code,[data-user-content],.message-content,.session-message-text,.inspiration-hook,.topic-title,.story-title,.story-hook,.session-title,.session-excerpt,[data-original-content]';
 const hasCJK=/[\u3400-\u9fff]/;
 const dirtyRoots=new Set();
 let fullRender=false;
 function translate(text){
  if(state.language!=='en'||!text||!hasCJK.test(text))return text;
  const trim=text.trim();if(state.catalog[trim])return text.replace(trim,state.catalog[trim]);
  if(trim==='1 个原文来源 ↗')return text.replace(trim,'1 original source ↗');
  let value=text.replace(/^收藏：/,'Save: ').replace(/^展开 (\d+)/,'Show $1').replace(/今日 (\d+) 批/g,'Today: $1 batches').replace(/(\d+) 批上限/g,'$1 batch limit').replace(/天至少 (\d+) 次、出现在 (\d+) /g,'days, at least $1 mentions across $2 ').replace(/(\d+) 个$/g,'$1').replace(/看下一组 · (\d+) 张/g,(_, n) => n === '1' ? 'Next card' : `Next ${n} cards`).replace(/共 (\d+) 个可聊的话题/g,(_, n) => n === '1' ? '1 topic to explore' : `${n} topics to explore`).replace(/来源 (\d+) 段会话/g,'Sources: $1 sessions').replace(/本批 (\d+)\/(\d+) 条/g,'This batch: $1/$2 cards');for(const key of keys)if(value.includes(key))value=value.split(key).join(state.catalog[key]);
  if(trim.startsWith('推荐依据：'))value=value.replace(/^Based on:\s*/, 'Based on: ').replace(/。\s*$/, '.');
  return value;
 }
 state.text=translate;
 function translateAttrs(el){
  if(!el||el.nodeType!==1||el.closest('[data-user-content]'))return;
  let records=attributes.get(el)||{};
  for(const name of ['placeholder','title','aria-label'])if(el.hasAttribute(name)){
   let r=records[name];if(!r||el.getAttribute(name)!==r.output)r={input:el.getAttribute(name)};
   r.output=translate(r.input);records[name]=r;if(el.getAttribute(name)!==r.output)el.setAttribute(name,r.output);
  }attributes.set(el,records);
 }
 function translateSubtree(root){
  if(!root||!root.isConnected)return;
  if(root.nodeType===Node.TEXT_NODE){
   if(!root.parentElement||root.parentElement.closest(skip))return;
   let record=originals.get(root);
   if(!record||root.nodeValue!==record.output)record={input:root.nodeValue};
   const output=translate(record.input);record.output=output;originals.set(root,record);
   if(root.nodeValue!==output)root.nodeValue=output;
   return;
  }
  if(root.nodeType!==Node.ELEMENT_NODE&&root!==document.documentElement)return;
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
  for(let node;node=walker.nextNode();){
   if(!node.parentElement||node.parentElement.closest(skip))continue;
   let record=originals.get(node);
   if(!record||node.nodeValue!==record.output)record={input:node.nodeValue};
   const output=translate(record.input);record.output=output;originals.set(node,record);
   if(node.nodeValue!==output)node.nodeValue=output;
  }
  if(root.nodeType===Node.ELEMENT_NODE)translateAttrs(root);
  root.querySelectorAll('[placeholder],[title],[aria-label]').forEach(translateAttrs);
 }
 function render(all=true){
  pending=false;document.documentElement.lang=state.language;
  if(all||fullRender||!dirtyRoots.size){
   fullRender=false;dirtyRoots.clear();
   translateSubtree(document.documentElement);
  }else{
   const roots=[...dirtyRoots];dirtyRoots.clear();
   for(const r of roots)translateSubtree(r);
  }
  const picker=document.querySelector('#tide-language');if(picker&&state.info)picker.value=state.info.preference;
  const detail=document.querySelector('#tide-language-status');
  if(detail&&state.info){
   const nextStatus=state.info.preference==='auto'?(state.language==='en'?'(English)':'（中文）'):'';
   if(detail.textContent!==nextStatus)detail.textContent=nextStatus;
  }
 }
 function schedule(records){
  if(Array.isArray(records)){
   for(const rec of records){
    if(rec.type==='childList'){for(const n of rec.addedNodes)dirtyRoots.add(n);}
    else if(rec.target)dirtyRoots.add(rec.target);
   }
  }else{fullRender=true;}
  if(!pending){pending=true;queueMicrotask(()=>render(false));}
 }
 let configInFlight=null, configCache=null, configCachedAt=0;
 window.tideFetchConfig=async(force=false)=>{
  if(!force&&configCache&&Date.now()-configCachedAt<1500)return configCache;
  if(!force&&configInFlight)return configInFlight;
  configInFlight=(async()=>{
   try{
    const response=await fetch('/api/config',{headers:{'X-Tide-Local':'1','X-Tide-Locale':state.language||navigator.language}});
    const data=await response.json();if(!response.ok)throw Error(data.error||'Could not load language settings');
    configCache=data;configCachedAt=Date.now();
    return data;
   }finally{configInFlight=null;}
  })();
  return configInFlight;
 };
 state.refresh=async(force=false)=>{
  const data=await window.tideFetchConfig(force);
  const changed=state.language!==data.language.language||state.info?.preference!==data.language.preference;
  state.info=data.language;state.language=data.language.language;render();
  if(changed)window.dispatchEvent(new CustomEvent('tide-language-change'));
 };
 state.choose=async language=>{
  const response=await fetch('/api/config',{method:'POST',headers:{'Content-Type':'application/json','X-Tide-Local':'1','X-Tide-Locale':state.language||navigator.language},body:JSON.stringify({defaults:{language}})});
  if(!response.ok)throw Error((await response.json()).error||'Could not save language');
  await state.refresh(true);schedule();
 };
 async function start(){
  state.catalog=await fetch('/messages-en.json').then(r=>r.json());keys=Object.keys(state.catalog).filter(k=>k.length>=4).sort((a,b)=>b.length-a.length);
  const bar=document.createElement('div');bar.className='tide-language-bar';
  bar.innerHTML='<label for="tide-language">语言</label> <select id="tide-language" title="设置共享推荐与界面语言（自动模式跟随对话语言）"><option value="auto">自动</option><option value="zh-CN">中文</option><option value="en">English</option></select> <small id="tide-language-status" data-user-content></small>';
  (document.querySelector('.topbar')||document.body).prepend(bar);bar.querySelector('select').onchange=async e=>{try{await state.choose(e.target.value);}catch(error){document.querySelector('#tide-language-status').textContent=error.message;}};
  new MutationObserver(schedule).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['title','placeholder','aria-label']});
  render();try{await state.refresh();}catch{document.querySelector('#tide-language-status').textContent=state.language==='en'?'Offline · using browser language':'离线 · 使用浏览器语言';}
 }
 document.readyState==='loading'?document.addEventListener('DOMContentLoaded',()=>start()):start();
 window.addEventListener('focus',()=>state.refresh().catch(()=>{}));
})();
