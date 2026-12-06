// Presentation and local interactions over real recommendation inventory.
const E = escapeHTML;
function badge(source){const m=SOURCE_META[source]||SOURCE_META.Tide;return `<span class="source-mark ${m.tone}" aria-hidden="true">${m.mark}</span>`;}
function topicSearchText(t){
 return [t.title,t.desc,t.cat,t.hook,t.why,...(t.references||[]).map(r=>r.title||r.quote||''),...(t.externalReferences||[]).map(r=>r.title||r.source||'')].join(' ').toLowerCase();
}
function preferenceBias(t){
 const prefs=window.tideSetup?.interestMixer?.preferences;
 if(!prefs)return 0;
 const hay=topicSearchText(t);
 if((prefs.prefer||[]).some(p=>p&&hay.includes(p.toLowerCase())))return 1;
 if((prefs.less||[]).some(p=>p&&hay.includes(p.toLowerCase())))return -1;
 return 0;
}
function preferenceExcluded(t){
 const excluded=window.tideSetup?.interestMixer?.preferences?.exclude||[];
 if(!excluded.length)return false;
 const hay=topicSearchText(t);
 return excluded.some(p=>p&&hay.includes(p.toLowerCase()));
}
function defaultOrder(){
 return [...topics.filter(t=>t.generated)].sort((a,b)=>preferenceBias(b)-preferenceBias(a));
}
order=defaultOrder();
function visibleItems(includeStacked=false){
 const externalSeen=new Set();
 return order.filter(t=>{
  if(!t.generated)return false;
  const matchesView=view==='discover'&&!t.deferred&&!['dismissed','known'].includes(t.feedback)||view==='saved'&&saved.has(t.id);
  const text=topicSearchText(t);
  if(!(matchesView&&(!query||text.includes(query.toLowerCase()))))return false;
  if(view==='discover'&&preferenceExcluded(t))return false;
  // Undispersed new cards live in the stack slot; a search looks through them too.
  if(view==='discover'&&!query&&!includeStacked&&isInspirationStacked(t.id))return false;
  // Apply the same diversity policy to older cached batches without deleting saved topics.
  if(view==='discover'&&!query){
   if((t.externalReferences||[]).length&&t.externalReferences.every(r=>r.seed))return false;
   const ids=(t.externalReferences||[]).filter(r=>!r.seed).map(r=>r.web_id).filter(Boolean);
   if(ids.some(id=>externalSeen.has(id)))return false;
   ids.forEach(id=>externalSeen.add(id));
  }
  return true;
 });
}
function renderCard(t,i){
 if(t.inspirationStack)return inspirationStackShell();
 return renderInspirationCard(t,i);
}
function feedColumnCount(){return innerWidth<=640?1:innerWidth<=960?2:innerWidth>=1600?4:3;}
let lastColumnCount=feedColumnCount();
const renderedMarkup=new WeakMap();
function updateMarkup(element,html){
 if(!element||renderedMarkup.get(element)===html)return;
 const expanded=[...element.querySelectorAll('details')].map(d=>d.open);
 element.innerHTML=html;renderedMarkup.set(element,html);
 element.querySelectorAll('details').forEach((d,i)=>{if(expanded[i])d.open=true;});
}
function renderFeed(results){
 const feed=$('#feed'),existing=new Map([...feed.querySelectorAll('.card')].map(el=>[el.dataset.id,el]));
 const count=feedColumnCount();
 feed.style.gridTemplateColumns=`repeat(${count}, minmax(0, 1fr))`;
 while(feed.children.length<count){const lane=document.createElement('div');lane.className='feed-lane';feed.append(lane);}
 const positions=Array(count).fill(0),keep=new Set();
 results.forEach((topic,i)=>{
  // Position is not card content: changing a neighbour must not replay its animation.
  const html=renderCard(topic,0);let card=existing.get(topic.id);
  if(!card||renderedMarkup.get(card)!==html){
   const template=document.createElement('template');template.innerHTML=html;
   const next=template.content.firstElementChild;
   if(card){next.style.animation='none';card.replaceWith(next);}
   card=next;renderedMarkup.set(card,html);
  }
  const column=i%count,lane=feed.children[column],anchor=lane.children[positions[column]++];
  if(anchor!==card){if(card.isConnected)card.style.animation='none';lane.insertBefore(card,anchor||null);}
  keep.add(card);
 });
 feed.querySelectorAll('.card').forEach(card=>{if(!keep.has(card))card.remove();});
 while(feed.children.length>count)feed.lastElementChild.remove();
 window.prepareInspirationImages?.(feed);
 syncInspirationStack(feed);
}
function render(){
 $$('.nav-item').forEach(b=>{b.classList.toggle('active',b.dataset.view===view);b.setAttribute('aria-current',b.dataset.view===view?'page':'false');});
 $('#saved-count').textContent=saved.size;
 const headings={discover:'灵感推荐',saved:'灵感收藏'};
 $('#page-title').textContent=headings[view]||headings.discover;$('#breadcrumb-current').textContent=headings[view]||headings.discover;
 const mixer=$('#interest-mixer');if(mixer)mixer.hidden=view!=='discover';
 const panel=$('#view-panel');panel.hidden=view!=='discover';
 const results=visibleItems();
 const items=view==='discover'?withInspirationStack(results):results;
 renderFeed(items);
 $('#empty-state').hidden=items.length>0;
 if(view==='saved'&&!items.length){
  $('#empty-state h2').textContent=window.tideI18n?.language==='en'?'No saved recommendations yet':'还没有收藏的卡片';
  $('#empty-state p').textContent=window.tideI18n?.language==='en'?'Save cards from Discover to revisit them anytime.':'在发现页点击书签图标，即可把值得回看的卡片收进这里。';
  $('#reset-feed').textContent=window.tideI18n?.language==='en'?'Back to Discover':'回到发现';
  $('#reset-feed').hidden=false;
 }
 renderInterestMixer?.();
 renderInspirationChrome();
}
function toast(message){
 clearTimeout(toastTimer);const target=$('#info-dialog[open]')||document.body;target.append($('#toast'));$('#toast').textContent=message;$('#toast').classList.add('visible');toastTimer=setTimeout(()=>$('#toast').classList.remove('visible'),2600);
}
function setView(next){
 if(!['discover','saved'].includes(next))next='discover';
 view=next;query='';$('#search').value='';history.replaceState(null,'','#'+next);render();window.scrollTo({top:0,behavior:'smooth'});
}
function openTopic(id){
 if(typeof id==='string'&&id.startsWith('session-')){openSession(id);return;}
 openInspiration(id);
}
function syncModalState(){document.body.classList.toggle('modal-open',!!$('dialog[open]'));}
function closeInfo(){document.body.append($('#toast'));$('#info-dialog').close();syncModalState();}
function dismissOnBackdrop(dialog,close){
 const outside=e=>{const r=dialog.getBoundingClientRect();return e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom;};
 let startedOutside=false;
 dialog.addEventListener('pointerdown',e=>{startedOutside=e.target===dialog&&outside(e);});
 dialog.addEventListener('pointercancel',()=>{startedOutside=false;});
 dialog.addEventListener('close',()=>{startedOutside=false;});
 dialog.addEventListener('click',e=>{
  const dismiss=startedOutside&&e.target===dialog&&outside(e);
  startedOutside=false;
  if(dismiss)close();
 });
}
function info(content){$('#info-dialog').classList.remove('inspiration-detail','setup-dialog');document.body.append($('#toast'));$('#info-content').innerHTML=content;if(!$('#info-dialog').open)$('#info-dialog').showModal();document.body.classList.add('modal-open');$('#info-dialog').scrollTop=0;}

document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.view)setView(b.dataset.view);
 if(b.dataset.open)openTopic(b.dataset.open);
 if(b.dataset.openSession)openSession(b.dataset.openSession,null,b.dataset.sessionTitle||'');
});
$('.brand').addEventListener('click',e=>{e.preventDefault();setView('discover');});
$('#search').placeholder='搜一个你感兴趣的问题';
$('#search').addEventListener('input',e=>{query=e.target.value;render();});
$('#reset-feed').addEventListener('click',()=>{if(query){query='';$('#search').value='';render();return;}if(view==='discover'){generateInspirations();return;}setView('discover');});
$('#manage-sources').addEventListener('click',()=>{location.href='/dashboard';});
$('#profile-button')?.addEventListener('click',()=>showSetup());
$('#close-info').addEventListener('click',closeInfo);
$('#info-dialog').addEventListener('cancel',e=>{e.preventDefault();closeInfo();});
dismissOnBackdrop($('#info-dialog'),closeInfo);
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key==='k'&&!$('dialog[open]')){e.preventDefault();$('#search').focus();}});
window.addEventListener('resize',()=>{const count=feedColumnCount();
 $('#feed').style.gridTemplateColumns=`repeat(${count}, minmax(0, 1fr))`;if(count!==lastColumnCount){lastColumnCount=count;render();}});
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(['discover','saved'].includes(next))setView(next);});
render();loadInspirations();
