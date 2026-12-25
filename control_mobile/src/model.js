export const ORIGIN='https://omnifactory.up.railway.app';
export const API='/api/control-mobile/v1';
export const ROUTES=Object.freeze({
 overview:'/admin', incidents:'/admin/attention', bots:'/admin/fleet',
 sites:'/admin/sites', releases:'/admin/sites/mobile', control_releases:'/admin/sites/mobile/control', security:'/account/control-device/security',
});
export const TABS=Object.freeze(['overview','bots','sites','releases','profile']);
export function safeUrl(key){
 if(!Object.prototype.hasOwnProperty.call(ROUTES,key)) throw Error('invalid');
 return ORIGIN+ROUTES[key];
}
export function deviceUrl(challenge){
 if(typeof challenge!=='string'||!(/^[A-Za-z0-9_-]{32}$/).test(challenge))throw Error('invalid');
 return ORIGIN+'/account/control-device?request='+encodeURIComponent(challenge);
}
export function pairing(value){
 if(!value||typeof value.challenge!=='string'||typeof value.code!=='string'||!(/^[A-Za-z0-9_-]{32}$/).test(value.challenge)||!(/^[0-9]{6}$/).test(value.code)||
    !Number.isInteger(value.expires_in)||value.expires_in<1||value.expires_in>300)throw Error('invalid');
 return {challenge:value.challenge,code:value.code,expires_in:value.expires_in};
}
export function session(value){
 if(!value||typeof value.token!=='string'||!(/^ocm_[A-Za-z0-9_-]{43}$/).test(value.token)||!Number.isInteger(value.expires_in)||value.expires_in<1||value.expires_in>3600)throw Error('invalid');
 return {token:value.token,expires_in:value.expires_in};
}
const num=v=>Number.isInteger(v)&&v>=0&&v<=Number.MAX_SAFE_INTEGER?v:null;
const states=new Set(['fresh','stale','degraded','awaiting_signal','unconfigured','unavailable']);
const siteStates=new Set(['response','unavailable','not_checked']);
const apiStates=new Set(['ok','unconfigured','unsupported','unavailable','unauthorized','not_checked','invalid','conflict']);
const ageStates=new Set(['recent','stale','unavailable','not_checked']);
const deployStates=new Set(['SUCCESS','FAILED','CRASHED','BUILDING','DEPLOYING','WAITING','SLEEPING','REMOVED','QUEUED','NEEDS_APPROVAL','INITIALIZING','SKIPPED','REMOVING']);
const releaseStates=new Set(['candidate','published','withdrawn','superseded']);
const stamp=v=>typeof v==='string'&&v.length<=40&&/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:Z| UTC)$/.test(v)?v:null;
export function sanitizeSnapshot(data){
 if(!data||data.schema!==1||!Array.isArray(data.bots)||!Array.isArray(data.sites)||!data.incidents||!data.security||data.security.role!=='owner'||data.security.scope!=='read_only') throw Error('invalid');
 const bots=[['food_porn','Food_Porn'],['numerologics','NumerologicsBot']].map(([id,name])=>{
  const b=data.bots.find(x=>x?.id===id)||{};
  return {id,name,state:states.has(b.state)?b.state:'unavailable',last_signal:stamp(b.last_signal)};
 });
 const sites=[['gen-os','GEN-OS'],['numerology','NumerologyPortal']].map(([id,name])=>{
  const s=data.sites.find(x=>x?.id===id)||{};
  return {id,name,http_status:num(s.http_status)>=100&&num(s.http_status)<=599?num(s.http_status):null,
   duration_ms:num(s.duration_ms),http_state:siteStates.has(s.http_state)?s.http_state:'not_checked',
   api_state:apiStates.has(s.api_state)?s.api_state:'not_checked',checked_at:stamp(s.checked_at),
   freshness:ageStates.has(s.freshness)?s.freshness:'not_checked',
   railway_state:deployStates.has(s.railway_state)?s.railway_state:null,railway_checked_at:stamp(s.railway_checked_at),
   railway_freshness:ageStates.has(s.railway_freshness)?s.railway_freshness:'not_checked'};
 });
 const readRegistry=q=>q?.available===true&&Array.isArray(q.builds)?{
  available:true,revision:num(q.revision),high_water:num(q.high_water),active_code:num(q.active_code),candidate_count:num(q.candidate_count),
  signer_configured:q.signer_configured===true,ci_configured:q.ci_configured===true,
  builds:q.builds.slice(0,12).filter(b=>b&&num(b.code)>0&&typeof b.version==='string'&&/^[0-9][0-9A-Za-z._+-]{0,39}$/.test(b.version))
   .map(b=>({code:b.code,version:b.version,state:releaseStates.has(b.state)?b.state:'unavailable',pinned:b.pinned===true,asset_verified:b.asset_verified===true,created_at:stamp(b.created_at),published_at:stamp(b.published_at)}))
 }:{available:false};
 const releases=readRegistry(data.releases),control_releases=readRegistry(data.control_releases);
 return {schema:1,as_of:stamp(data.as_of),incidents:{overdue_leads:num(data.incidents.overdue_leads),new_leads:num(data.incidents.new_leads),support_waiting:num(data.incidents.support_waiting)},bots,sites,releases,control_releases,security:{role:'owner',scope:'read_only',expires_at:stamp(data.security.expires_at)}};
}
export const demoSnapshot=()=>sanitizeSnapshot({schema:1,as_of:'2026-12-25T00:00:00Z',
 incidents:{overdue_leads:2,new_leads:12,support_waiting:3},
 bots:[{id:'food_porn',state:'fresh',last_signal:'2026-12-25T00:00:00Z'},{id:'numerologics',state:'stale',last_signal:'2026-12-24T23:30:00Z'}],
 sites:[{id:'gen-os',http_status:200,duration_ms:125,http_state:'response',api_state:'ok',checked_at:'2026-12-25T00:00:00Z',freshness:'recent',railway_state:'SUCCESS',railway_checked_at:'2026-12-25T00:00:00Z',railway_freshness:'recent'},
 {id:'numerology',http_status:null,http_state:'not_checked',api_state:'unsupported',freshness:'not_checked',railway_state:'SLEEPING',railway_freshness:'stale',railway_checked_at:'2026-12-24T22:00:00Z'}],
 releases:{available:true,revision:1,high_water:3,active_code:null,candidate_count:1,signer_configured:true,ci_configured:true,
 builds:[{code:4,version:'0.3.1',state:'candidate',pinned:true,asset_verified:false,created_at:'2026-12-25T00:00:00Z'},{code:3,version:'0.3.0',state:'withdrawn',pinned:true,asset_verified:true,created_at:'2026-12-24T23:00:00Z'}]},
 control_releases:{available:true,revision:1,high_water:1,active_code:1,candidate_count:1,signer_configured:true,ci_configured:true,builds:[{code:2,version:'0.2.0',state:'candidate',pinned:true,asset_verified:false,created_at:'2026-12-25T00:00:00Z'},{code:1,version:'0.1.0',state:'published',pinned:true,asset_verified:true,created_at:'2026-12-24T23:00:00Z'}]},
 security:{role:'owner',scope:'read_only',expires_at:null}});
const SIG=/^[a-f0-9]{64}$/;
const PKG='ua.omnifactory.control.mobile';
const versionName=/^[0-9][0-9A-Za-z._+-]{0,39}$/;
const privateAsset=/^https:\/\/github\.com\/BondarevEugene\/OmniFactory-Control-Releases\/releases\/download\/control-android-c([1-9][0-9]{0,9})\/OmniFactory-Control\.apk$/;
export function installedInfo(value){
 if(!value||value.package!==PKG||!Number.isInteger(value.version_code)||value.version_code<1||value.version_code>2100000000||
    typeof value.version_name!=='string'||!versionName.test(value.version_name)||typeof value.signer_sha256!=='string'||!SIG.test(value.signer_sha256)) throw Error('invalid');
 return {package:value.package,code:value.version_code,version:value.version_name,signer:value.signer_sha256};
}
export function checkOffer(value,installed){
 if(value===null)return {kind:'none'};
 if(!value||value.schema!==1||value.app!=='omni-control'||value.platform!=='android'||value.channel!=='stable'||value.package!==PKG||
    !Number.isInteger(value.version_code)||value.version_code<1||value.version_code>2100000000||
    typeof value.version_name!=='string'||!versionName.test(value.version_name)||typeof value.sha256!=='string'||!SIG.test(value.sha256)||
    typeof value.signer_sha256!=='string'||!SIG.test(value.signer_sha256)||!Number.isInteger(value.bytes)||value.bytes<1||value.bytes>104857600||
    typeof value.url!=='string'||!privateAsset.test(value.url)||Number(privateAsset.exec(value.url)[1])!==value.version_code||!stamp(value.published_at))throw Error('invalid');
 if(value.version_code<=installed.code)return {kind:'none'};
 if(value.signer_sha256!==installed.signer)return {kind:'blocked',version:value.version_name};
 return {kind:'available',version:value.version_name,code:value.version_code,sha256:value.sha256,url:value.url,bytes:value.bytes};
}
