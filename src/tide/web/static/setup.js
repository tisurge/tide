// Homepage reads configuration and Interest Mixer state once; detailed editing lives in the Dashboard.
window.tideSetup={ready:false,settings:null,interestMixer:{items:[],preferences:{prefer:[],less:[],exclude:[]}}};
async function loadSetup(open=false){
 if(open){showSetup();return;}
 try{
  const result=await sessionRequest('/api/config');
  Object.assign(window.tideSetup,result,{ready:true});
  order=defaultOrder();
  render();
  if(inspirationRevision<0)await loadInspirations();
  else if(!topics.some(t=>t.generated)&&inspirationState.available>=(window.tideSetup.settings?.defaults?.count||5)&&!initialDeliveryPending){
   initialDeliveryPending=true;generateInspirations().finally(()=>{initialDeliveryPending=false;});
  }
 }catch(error){toast('启动设置未能读取：'+error.message);}
}
function showSetup(){location.assign('/dashboard#settings-pane');}
document.addEventListener('click',e=>{if(e.target.closest('[data-inspiration-action="settings"]'))showSetup();});
loadSetup();
