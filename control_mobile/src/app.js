import {Capacitor,CapacitorHttp,registerPlugin} from '@capacitor/core';
import {App} from '@capacitor/app';
import {Browser} from '@capacitor/browser';
import {ORIGIN,API,TABS,safeUrl,deviceUrl,pairing,session,sanitizeSnapshot,demoSnapshot,installedInfo,checkOffer} from './model.js';
import {words} from './copy.js';
import releaseVersion from '../release-version.json';
const ControlRelease=registerPlugin('ControlRelease');
const ControlDevice=registerPlugin('ControlDevice');
const root=document.getElementById('root'),shield=document.getElementById('shield');
const native=Capacitor.isNativePlatform();
const deviceKeyAvailable=()=>native&&Capacitor.isPluginAvailable('ControlDevice');
let lang=['ru','uk','en'].includes(navigator.language.slice(0,2))?navigator.language.slice(0,2):'ru';
let trusted=null;
let token='',expiry=0,device=null,data=null,demo=false,busy=false,error='',tab='overview',background=0,generation=0,timer,updateState={kind:'unknown'};
const t=k=>words(lang,k);
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths={overview:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',bots:'<rect x="4" y="7" width="16" height="13" rx="4"/><path d="M12 3v4m-4 6h1m6 0h1m-7 3h6"/>',sites:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18m-6 4 2 2-2 2m-6-4-2 2 2 2"/>',releases:'<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M9 15l3-3 3 3m-3-3v6M10 5h4"/>',profile:'<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',refresh:'<path d="M20 11a8 8 0 1 0-2 6m2-12v6h-6"/>',arrow:'<path d="M6 18 18 6m-8 0h8v8"/>',warn:'<path d="m12 3 10 18H2zM12 10v5m0 3h.01"/>',lock:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',queue:'<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 8h8m-8 4h8m-8 4h5"/>'};
const icon=k=>'<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">'+(paths[k]||paths.overview)+'</svg>';
const format=v=>v===null||v===undefined?'—':typeof v==='number'?new Intl.NumberFormat(lang).format(v):esc(v);
const badge=(state,label)=>'<span class="badge '+(['fresh','recent','ok','published','SUCCESS','verified','configured'].includes(state)?'good':['stale','degraded','FAILED','CRASHED','unavailable','withdrawn'].includes(state)?'warn':'neutral')+'"><i></i>'+esc(label||t(state))+'</span>';
const btn=(key,label)=>'<button class="link" data-web="'+key+'">'+icon('arrow')+esc(t(label))+'</button>';
const brand=()=>'<div class="brand"><img src="./icon.svg" alt=""><div><b>OMNIFACTORY</b><small>CONTROL / '+esc(releaseVersion.version_name)+'</small></div></div>';
const banner=()=>error?'<p class="notice" role="status">'+esc(t(error))+'</p>':'';
const language=()=>'<div class="lang">'+['ru','uk','en'].map(k=>'<button data-lang="'+k+'" aria-pressed="'+(k===lang)+'">'+k.toUpperCase()+'</button>').join('')+'</div>';
function login(){
 let content='<div class="login-hero"><img class="hero-mark" src="./icon.svg" alt=""><div class="eyebrow">'+t('pilot')+'</div><h1>'+t('login_title')+'</h1><p>'+t('login_intro')+'</p></div>'+banner();
 if(device)content+='<section class="panel pairing"><h2>'+t('code_title')+'</h2><div class="code" aria-label="'+t('code_title')+'">'+esc(device.code)+'</div><p>'+t('code_hint')+'</p><button class="primary" data-open-browser>'+t('browser')+' '+icon('arrow')+'</button><button class="primary" data-finish>'+t('finish')+'</button><button class="secondary" data-cancel>'+t('cancel')+'</button></section>';
 else content+='<section class="panel stack"><button class="primary" data-start>'+icon('lock')+t('sign_in')+'</button><p>'+t('login_scope')+'</p><button class="secondary" data-demo>'+t('demo')+'</button><small>'+t('demo_hint')+'</small></section>';
 return '<main class="shell login">'+brand()+content+language()+'<small class="footer-copy">OMNIFACTORY · MOBILE CONTROL</small></main>';
}
function metric(label,val,style='',symbol='queue'){return '<article class="metric '+style+'"><div class="metric-label">'+icon(symbol)+'<span>'+t(label)+'</span></div><strong>'+format(val)+'</strong></article>'}
function panel(title,html,action=''){return '<section class="panel"><div class="panel-head"><h2>'+t(title)+'</h2>'+action+'</div>'+html+'</section>'}
function rowsBots(){
 return data.bots.map(b=>'<article class="service"><div class="service-top"><span class="service-icon">'+icon('bots')+'</span><div class="service-name"><b>'+esc(b.name)+'</b><small>'+t('monitored')+'</small></div>'+badge(b.state)+'</div><div class="line"><span>'+t('last_signal')+'</span><b>'+format(b.last_signal)+'</b></div></article>').join('')
}
function overview(){
 const n=data.bots.filter(b=>b.state==='fresh').length,total=data.bots.length,ratio=total?n/total:0;
 const arc=100*ratio;
 return (!demo&&updateState.kind==='available'?updates():'')+'<section class="panel hero"><div class="hero-copy"><div class="eyebrow">'+t('control_room')+'</div><h2>'+t('monitored')+'</h2><p>'+t('signal_hint')+'</p></div><div class="ring"><svg viewBox="0 0 106 106" aria-hidden="true"><circle cx="53" cy="53" r="44" fill="none" stroke="#293745" stroke-width="8"/><circle cx="53" cy="53" r="44" fill="none" stroke="#a6d7ad" stroke-width="8" pathLength="100" stroke-dasharray="'+arc+' 100" transform="rotate(-90 53 53)" stroke-linecap="round"/></svg><div><b>'+n+'/'+total+'</b><small>'+t('signal')+'</small></div></div></section>'+
 '<div class="metrics">'+metric('overdue',data.incidents.overdue_leads,'warm','warn')+metric('new_leads',data.incidents.new_leads,'blue')+metric('waiting',data.incidents.support_waiting,'blue')+'</div><p class="hint">'+t('info_agg')+'</p>'+
 panel('bots',rowsBots(),btn('bots','open_fleet'))+
 panel('attention','<div class="stack">'+btn('incidents','open_queue')+btn('overview','open_admin')+'</div>');
}
function bots(){return panel('monitored',rowsBots(),btn('bots','open_fleet'))+'<p class="hint">'+t('signal_hint')+'</p>'}
function sites(){
 const items=data.sites.map(s=>'<article class="service site"><div class="service-top"><span class="service-icon">'+icon('sites')+'</span><div class="service-name"><b>'+esc(s.name)+'</b><small>'+t('checked_at')+' · '+format(s.checked_at)+'</small></div>'+badge(s.freshness)+'</div>'+
 '<div class="site-metrics"><div><small>HTTP</small><strong class="'+(s.freshness==='recent'&&s.http_status>=200&&s.http_status<400?'text-good':'')+'">'+format(s.http_status)+'</strong><small>'+format(s.duration_ms)+' ms</small></div><div><small>'+t('api_state')+'</small>'+badge(s.api_state)+'</div><div><small>'+t('deploy')+'</small>'+badge(s.railway_state||'neutral',s.railway_state||t('unknown'))+'<small>'+t(s.railway_freshness)+'</small></div></div></article>').join('');
 return panel('sites',items,btn('sites','open_sites'))+'<p class="hint">'+t('http_hint')+'</p>';
}
function releaseCards(r,title,registry){
 const route=title==='control'?'control_releases':'releases';
 if(!r?.available)return panel(title,'<p class="notice">'+t('unavailable')+'</p>',btn(route,'open_release'));
 let html=panel(title,'<div class="metrics">'+metric('active',r.active_code,'blue','releases')+metric('high_water',r.high_water)+metric('candidates',r.candidate_count,'warm')+'</div><div class="gates"><div>'+icon('lock')+'<b>'+t('signer')+'</b>'+badge(r.signer_configured?'configured':'unconfigured')+'</div><div>'+icon('queue')+'<b>'+t('ci')+'</b>'+badge(r.ci_configured?'configured':'unconfigured')+'</div><div>'+icon('releases')+'<b>'+t('revision')+'</b><strong>'+format(r.revision)+'</strong></div></div>',btn(route,'open_release'));
 html+=panel(registry,r.builds.length?r.builds.map(b=>'<article class="service"><div class="service-top"><span class="service-icon">'+icon('releases')+'</span><div class="service-name"><b>v'+esc(b.version)+'</b><small>#'+format(b.code)+' · '+format(b.created_at)+'</small></div>'+badge(b.state)+'</div><div class="line"><span>'+t('signer')+'</span>'+badge(b.pinned?'configured':'unconfigured')+'</div><div class="line"><span>APK SHA-256</span>'+badge(b.asset_verified?'verified':'not_verified')+'</div></article>').join(''):'<p>'+t('no_builds')+'</p>');
 return html;
}
function releases(){return releaseCards(data.releases,'genos','build_registry')+releaseCards(data.control_releases,'control','control_registry')+'<p class="hint">'+t('release_hint')+'</p>'}
function updates(){
 let content='<p class="hint">'+t(demo?'demo_hint':updateState.kind==='none'?'update_none':updateState.kind==='blocked'?'update_blocked':'update_unknown')+'</p>';
 if(!demo&&updateState.kind==='available')content='<article class="service"><div class="service-top"><span class="service-icon">'+icon('releases')+'</span><div class="service-name"><b>v'+esc(updateState.version)+'</b><small>#'+format(updateState.code)+'</small></div>'+badge('verified',t('update_cert'))+'</div><p>'+t('update_available')+'</p><button class="primary" data-update>'+icon('arrow')+t('update_download')+'</button><small>'+t('update_hint')+'</small></article>';
 return panel('updates',content);
}
function profile(){
 return panel('profile','<div class="profile-icon">'+icon('profile')+'</div><div class="line"><span>'+t('scope')+'</span><b>'+t('owner')+' · '+t('read_only')+'</b></div><div class="line"><span>'+t('expires')+'</span><b>'+format(data.security.expires_at)+'</b></div>'+(trusted?'<div class="line"><span>'+t('device_no')+'</span><b>'+esc(trusted.device_id.slice(0,12))+'</b></div>':'')+'<div class="line"><span>'+t('version')+'</span><b>'+esc(releaseVersion.version_name)+'</b></div><p class="hint">'+t('security_hint')+'</p>'+btn('security','open_security'))+
 updates()+panel('identity','<p class="hint">'+t('identity_hint')+'</p>')+panel('lang',language())+'<section class="panel stack"><p class="hint">'+t('no_pii')+'</p><button class="secondary" data-logout>'+t(demo?'demo_end':'logout')+'</button></section>';
}
const views={overview,bots,sites,releases,profile};
function render(){
 document.documentElement.lang=lang;
 if(!token&&!demo)root.innerHTML=login();
 else root.innerHTML='<main class="shell"><header class="top">'+brand()+'<button class="round" data-refresh aria-label="'+t('refresh')+'">'+icon('refresh')+'</button></header>'+(demo?'<p class="demo-banner">'+t('demo_banner')+'</p>':'')+
 '<div class="intro"><span class="eyebrow">'+t('as_of')+' · '+format(data?.as_of)+'</span><h1>'+t(tab)+'</h1></div>'+banner()+
 (data?views[tab]():'<section class="panel stack"><p>'+t(busy?'loading':'offline')+'</p><button class="primary" data-refresh>'+t('retry')+'</button><button class="secondary" data-logout>'+t('logout')+'</button></section>')+
 '<p class="hint">'+t('browse_note')+'</p></main><nav class="nav" aria-label="OmniFactory">'+TABS.map(k=>'<button data-tab="'+k+'" aria-current="'+(k===tab?'page':'false')+'">'+icon(k)+'<span>'+t(k)+'</span></button>').join('')+'</nav>';
 if(busy)root.querySelectorAll('button').forEach(b=>b.disabled=true);
}
function clear(message=''){
 generation++;token='';expiry=0;device=null;data=null;demo=false;updateState={kind:'unknown'};busy=false;tab='overview';error=message;clearTimeout(timer);render();
}
async function api(path,method='GET',body){
 if(!native)throw Error('native_only');
 if(!['device-start','device-redeem','device-start-v2','device-redeem-v2','renewal-start','renewal-finish','snapshot','logout','release'].includes(path))throw Error('invalid');
 const headers={'X-Omni-Control':'1','Accept':'application/json','Content-Type':'application/json'};
 if(token&&!path.startsWith('renewal-'))headers.Authorization='Bearer '+token;
 let r;
 try{r=await CapacitorHttp.request({url:ORIGIN+API+'/'+path,method,headers,data:body,responseType:'json',disableRedirects:true,connectTimeout:8000,readTimeout:15000})}catch{throw Error('offline')}
 if(path==='release'&&r.status===404&&r.data?.error==='no_release')return null;
 if(r.status!==200){
  const code=r.data?.error;
  if(['pending','forbidden','used','locked','expired','too_many_sessions','invalid','retry','unavailable'].includes(code))throw Error(code);
  throw Error(r.status===401||r.status===403?'expired':'offline');
 }
 if(!r.data||typeof r.data!=='object')throw Error('invalid');
 return r.data;
}
async function run(task){
 if(busy)return;const g=generation;busy=true;error='';render();
 try{await task(g)}catch(e){if(g!==generation)return;const code=['offline','invalid','native_only','pending','forbidden','expired','used','locked','too_many_sessions','retry','unavailable'].includes(e.message)?e.message:'invalid';if(token&&['forbidden','expired'].includes(code)){trusted=null;clear('expired');}else error=code}
 finally{if(g===generation){busy=false;render()}}
}
async function refresh(g){
 if(demo){data=demoSnapshot();return}
 if(Date.now()>=expiry){
  if(!trusted){clear('expired');return}
  await renew(g);
 }
 if(g!==generation)return;
 data=null;
 let raw;
 try{raw=await api('snapshot')}catch(e){
  if(trusted&&['expired','forbidden'].includes(e.message)){await renew(g);if(g!==generation)return;raw=await api('snapshot')}else throw e;
 }
 const next=sanitizeSnapshot(raw);
 if(g===generation){data=next;await checkUpdates(g);}
}
async function checkUpdates(g){
 updateState={kind:'unknown'};
 if(!native||!Capacitor.isPluginAvailable('ControlRelease'))return;
 try{const installed=installedInfo(await ControlRelease.installedInfo());const offer=await api('release');if(g===generation)updateState=checkOffer(offer,installed)}catch(e){if(g===generation&&['forbidden','expired'].includes(e.message))clear('expired')}
}
function keyIdentity(value){
 if(!value||value.available!==true||typeof value.device_id!=='string'||!(/^[a-f0-9]{64}$/.test(value.device_id))||
 typeof value.device_key!=='string'||!(/^[A-Za-z0-9_-]{100,180}$/.test(value.device_key))||
 typeof value.device_label!=='string'||value.device_label.length<1||value.device_label.length>80)throw Error('invalid');
 return value;
}
async function sign(purpose,challenge){
 if(!/^[A-Za-z0-9_-]{32}$/.test(challenge))throw Error('invalid');
 const reply=await ControlDevice.sign({purpose,challenge});
 if(typeof reply.signature!=='string'||!(/^[A-Za-z0-9_-]{80,120}$/.test(reply.signature)))throw Error('invalid');
 return reply.signature;
}
function installGrant(grant){
 token=grant.token;expiry=Date.now()+grant.expires_in*1000;
 clearTimeout(timer);
 timer=setTimeout(()=>{if(!busy&&trusted)run(refresh);else if(!trusted)clear('expired')},Math.max(1000,grant.expires_in*1000+100));
}
async function renew(g){
 if(!trusted)throw Error('expired');
 const {challenge}=await api('renewal-start','POST',{device_id:trusted.device_id});
 const signature=await sign('renew',challenge);
 const grant=session(await api('renewal-finish','POST',{device_id:trusted.device_id,challenge,signature}));
 if(g===generation)installGrant(grant);
}
async function restore(g){
 if(!deviceKeyAvailable())return;
 const value=await ControlDevice.identity({create:false});
 if(value?.available!==true)return;
 trusted=keyIdentity(value);
 try{await renew(g);if(g===generation)await refresh(g)}catch(e){
  if(['forbidden','expired'].includes(e.message)){trusted=null;clear('expired');return}
  throw e;
 }
}
const randomProof=()=>btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
async function start(g){
 const proof=randomProof();
 const h=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(proof))),b=>b.toString(16).padStart(2,'0')).join('');
 let identity=null;
 if(deviceKeyAvailable())identity=keyIdentity(await ControlDevice.identity({create:true}));
 const pair=pairing(await api(identity?'device-start-v2':'device-start','POST',identity?
  {proof_sha256:h,device_key:identity.device_key,device_label:identity.device_label}:{proof_sha256:h}));
 if(g===generation)device={...pair,proof,identity,deadline:Date.now()+pair.expires_in*1000};
}
async function finish(g){
 if(!device||Date.now()>=device.deadline){clear('expired');return}
 const paired=device.identity;
 const body={challenge:device.challenge,proof:device.proof};
 if(paired)body.signature=await sign('pair',device.challenge);
 const grant=session(await api(paired?'device-redeem-v2':'device-redeem','POST',body));
 if(g!==generation)return;
 trusted=paired;installGrant(grant);device=null;
 await refresh(g);
}
function open(url){
 if(!native){error='native_only';render();return}
 Browser.open({url}).catch(()=>{error='offline';render()});
}
root.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b||busy)return;const d=b.dataset;
 if(d.lang){lang=d.lang;render();return}
 if('demo'in d){clear();demo=true;data=demoSnapshot();render();return}
 if('start'in d){if(!native){error='native_only';render();return}run(start);return}
 if('cancel'in d){clear();return}
 if('openBrowser'in d){if(device&&Date.now()<device.deadline)open(deviceUrl(device.challenge));else clear('expired');return}
 if('finish'in d){run(finish);return}
 if(d.tab&&TABS.includes(d.tab)){tab=d.tab;render();scrollTo(0,0);return}
 if('refresh'in d){run(refresh);return}
 if('update'in d){if(!demo&&token&&Date.now()<expiry&&updateState.kind==='available')open(updateState.url);return}
 if(d.web){if(demo){error='demo_link';render();return}open(safeUrl(d.web));return}
 if('logout'in d){if(demo){clear();return}run(async g=>{let message='';try{if(trusted&&Date.now()>=expiry)await renew(g);if(token)await api('logout','POST')}catch{message='logout_local'}finally{if(trusted){try{await ControlDevice.clear()}catch{message='unavailable'}trusted=null}clear(message)}})}
});
if(native){
 App.addListener('appStateChange',({isActive})=>{
  if(!isActive){background=Date.now();shield.hidden=false;return}
  shield.hidden=true;
  if(token&&!trusted&&(Date.now()>=expiry||(background&&Date.now()-background>300000))){clear('expired');return}
  if(device&&Date.now()>=device.deadline){clear('expired');return}
  if((token||trusted)&&!busy)run(refresh);
 }).catch(()=>{});
 App.addListener('backButton',()=>{if(busy)return;if(tab!=='overview'&&(demo||token)){tab='overview';render()}else App.minimizeApp().catch(()=>{})}).catch(()=>{});
}
render();
if(deviceKeyAvailable())run(restore);
