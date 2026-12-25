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
