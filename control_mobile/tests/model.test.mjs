import {test} from 'node:test';
import assert from 'node:assert/strict';
import {safeUrl,deviceUrl,pairing,session,sanitizeSnapshot,demoSnapshot} from '../src/model.js';
test('allowlisted external routes and non-secret challenge correlation',()=>{
 assert.equal(safeUrl('releases'),'https://omnifactory.up.railway.app/admin/sites/mobile');
 assert.throws(()=>safeUrl('https://evil.example'));
 assert.throws(()=>safeUrl('__proto__'));
 assert.equal(deviceUrl('A'.repeat(32)),'https://omnifactory.up.railway.app/account/control-device?request='+'A'.repeat(32));
 assert.throws(()=>deviceUrl('https://bad.example'));
 assert.throws(()=>pairing({challenge:'A'.repeat(32),code:'123456',expires_in:301}));
 assert.throws(()=>session({token:'web-cookie',expires_in:60}));
});
test('narrow snapshot drops unapproved data, preserves unknown and exact state',()=>{
 const d=demoSnapshot();
 d.customer_email='secret@example.test';d.bots[0].name='<script>';d.bots[0].state='invented';d.sites[0].http_status=999;d.releases.builds[0].notes='secret';
 d.incidents.new_leads='12';
 const x=sanitizeSnapshot(d);
 assert.equal(x.bots[0].name,'Food_Porn');assert.equal(x.bots[0].state,'unavailable');
 assert.equal(x.sites[0].http_status,null);assert.equal(x.incidents.new_leads,null);
 assert.equal(x.customer_email,undefined);assert.equal(x.releases.builds[0].notes,undefined);
 assert.throws(()=>sanitizeSnapshot({...d,security:{role:'operator',scope:'read_only'}}));
 assert.throws(()=>sanitizeSnapshot({...d,schema:2}));
});
import {installedInfo,checkOffer} from '../src/model.js';
test('closed Control update requires exact package, higher code, stable signer and canonical private asset',()=>{
 const installed=installedInfo({package:'ua.omnifactory.control.mobile',version_code:1,version_name:'0.1.0',signer_sha256:'a'.repeat(64)});
 const offer={schema:1,app:'omni-control',platform:'android',channel:'stable',package:'ua.omnifactory.control.mobile',version_code:2,version_name:'0.2.0',signer_sha256:'a'.repeat(64),sha256:'b'.repeat(64),bytes:12345,url:'https://github.com/BondarevEugene/OmniFactory-Control-Releases/releases/download/control-android-c2/OmniFactory-Control.apk',published_at:'2026-12-25T00:00:00Z',notes:'fixture'};
 assert.equal(checkOffer(offer,installed).kind,'available');
 assert.equal(checkOffer({...offer,signer_sha256:'c'.repeat(64)},installed).kind,'blocked');
 assert.equal(checkOffer({...offer,version_code:1,url:offer.url.replace('c2','c1')},installed).kind,'none');
 assert.equal(checkOffer(null,installed).kind,'none');
 for(const override of [{package:'ua.omnifactory.genos.mobile'},{url:offer.url+'?token=private'},{url:offer.url.replace('c2','c3')},{url:offer.url.replace('OmniFactory-Control-Releases','Personal_Web_Spase')},{version_code:0}])assert.throws(()=>checkOffer({...offer,...override},installed));
});
