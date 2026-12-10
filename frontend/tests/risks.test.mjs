import test from 'node:test';import assert from 'node:assert/strict';
import {inspectionPayload,filterAlerts,summarize,allowedTransitions,formatTime,label,types} from '../src/utils/riskFormatters.js';
import {createRisksApi} from '../src/services/risksApi.js';
import {sampleAlerts,createPreviewClient} from '../src/risks-preview/fixtures.js';
const form={unit_id:'1',rental_id:'',inspected_at:'2026-11-26T20:00',damage_level:'2',usage_days_since_service:'0',notes:''};
const response=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});
const options={requestKey:'12345678-1234-4234-8234-123456789abc'};
test('valid form, nullable rental, UTC time',()=>{let {payload,errors}=inspectionPayload(form);assert.deepEqual(errors,{});assert.equal(payload.rental_id,null);assert.equal(payload.damage_level,2);assert.ok(payload.inspected_at.endsWith('Z'));});
for(const [k,v] of [['unit_id',''],['unit_id','0'],['unit_id','9007199254740992'],['rental_id','1.5'],['damage_level','4'],['usage_days_since_service','-1'],['usage_days_since_service',''],['inspected_at','2026-02-30T20:00'],['notes','x'.repeat(2001)]])test(`reject ${k} ${v.length>30?'too long':v}`,()=>assert.ok(inspectionPayload({...form,[k]:v}).errors[k]));
test('type and status filters',()=>{assert.equal(filterAlerts(sampleAlerts,{alert_type:'overlap'}).length,1);assert.equal(filterAlerts(sampleAlerts,{alert_type:'overdue'}).length,1);assert.equal(filterAlerts(sampleAlerts,{status:'open',severity:'medium'}).length,2);});
test('summary counts exact scope',()=>{assert.deepEqual(summarize(sampleAlerts),{overlap:1,overdue:1,damage:1,service_due:1});assert.equal(summarize([]).damage,0);});
test('transitions fail closed and reject unknown',()=>{assert.deepEqual(allowedTransitions(undefined,'open'),[]);assert.deepEqual(allowedTransitions({resolved:[]},'resolved'),[]);assert.deepEqual(allowedTransitions({open:['resolved','resolved','evil','open']},'open'),['resolved']);});
test('timezone and unknown label',()=>{assert.equal(formatTime('2026-11-26T12:00:00Z','Asia/Taipei'),formatTime('2026-11-26T20:00:00+08:00','Asia/Taipei'));assert.equal(formatTime('2026-11-26T12:00:00'),'時間未提供');assert.match(label(types,'new_kind'),/未知/);});
test('GET uses real path, cookie credentials, array validation',async()=>{const api=createRisksApi(async (url,o)=>{assert.equal(url,'/api/v1/alerts');assert.equal(o.method,'GET');assert.equal(o.credentials,'same-origin');assert.equal(o.headers.Authorization,undefined);return response(sampleAlerts);});assert.deepEqual(await api.getAlerts(options),sampleAlerts);});
test('empty array is not an error',async()=>assert.deepEqual(await createRisksApi(async()=>response([])).getAlerts(options),[]));
test('POST sends snake_case and requires 201',async()=>{const {payload}=inspectionPayload(form);const api=createRisksApi(async(url,o)=>{assert.equal(url,'/api/v1/inspections');assert.equal(o.method,'POST');assert.equal(o.headers['X-Auth-Request'],'1');assert.equal(o.headers['Idempotency-Key'],options.requestKey);assert.deepEqual(JSON.parse(o.body),payload);return response({...payload,inspection_id:1},201);});assert.equal((await api.createInspection(payload,options)).inspection_id,1);});
test('PATCH sends only status',async()=>{const api=createRisksApi(async(url,o)=>{assert.equal(url,'/api/v1/alerts/1');assert.equal(o.method,'PATCH');assert.equal(o.headers['X-Auth-Request'],'1');assert.deepEqual(JSON.parse(o.body),{status:'resolved'});return response({...sampleAlerts[0],status:'resolved'});});assert.equal((await api.updateAlertStatus(1,{status:'resolved'},options)).status,'resolved');});
for(const status of [400,401,403,404,409,422,500,503])test(`HTTP ${status} sanitized`,async()=>assert.rejects(createRisksApi(async()=>response({message:'PRIVATE SQL STACK'},status)).getAlerts(options),e=>e.status===status&&!e.message.includes('PRIVATE')));
test('missing request key blocks inspection',async()=>{let called=false;await assert.rejects(createRisksApi(async()=>{called=true;}).createInspection(inspectionPayload(form).payload),e=>e.status===422);assert.equal(called,false);});
test('network failure',async()=>assert.rejects(createRisksApi(async()=>{throw Error('secret');}).getAlerts(options),e=>e.status===0&&!e.message.includes('secret')));
test('invalid response and duplicates rejected',async()=>{for(const data of [{items:[]},[{}],[sampleAlerts[0],sampleAlerts[0]]])await assert.rejects(createRisksApi(async()=>response(data)).getAlerts(options),e=>e.status===0);});
test('PATCH mismatched response rejected',async()=>assert.rejects(createRisksApi(async()=>response(sampleAlerts[0])).updateAlertStatus(1,{status:'resolved'},options),e=>e.status===0));
test('preview isolated and reset',async()=>{const p=createPreviewClient();await p.createInspection(inspectionPayload(form).payload);assert.equal((await p.getAlerts()).length,5);await p.updateAlertStatus(1,{status:'resolved'});assert.equal((await p.getAlerts()).find(a=>a.alert_id===1).status,'resolved');assert.equal((await createPreviewClient().getAlerts()).length,4);});
test('R08 POST wrong record identity or data rejected',async()=>{const {payload}=inspectionPayload(form);for(const change of [{unit_id:2},{rental_id:9},{damage_level:0},{notes:'different'},{usage_days_since_service:5},{inspected_at:'2026-11-27T12:00:00Z'}]){const api=createRisksApi(async()=>response({...payload,inspection_id:1,...change},201));await assert.rejects(api.createInspection(payload,options),e=>e.status===0);}});

test('cursor page sends server-side filters and validates order',async()=>{
  const rows=[sampleAlerts[2],sampleAlerts[1]];
  const api=createRisksApi(async(url,o)=>{assert.equal(url,'/api/v1/alerts/page?limit=2&before_id=4&status=open');assert.equal(o.headers.Authorization,undefined);return response({items:rows,next_before_id:2});});
  assert.deepEqual(await api.getAlertPage({limit:2,beforeId:4,filters:{status:'open'}}),{items:rows,next_before_id:2});
  for(const invalid of [{items:rows.reverse(),next_before_id:2},{items:[],next_before_id:1}])await assert.rejects(createRisksApi(async()=>response(invalid)).getAlertPage(),e=>e.status===0);
});
test('request timeout covers headers and response body',async()=>{
  for(const fetchImpl of [()=>new Promise(()=>{}),async()=>({status:200,ok:true,json:()=>new Promise(()=>{})})]){
    await assert.rejects(createRisksApi(fetchImpl,{timeoutMs:15}).getAlertPage(),e=>e.code==='timeout');
  }
});
test('external cancellation propagates and does not look like timeout',async()=>{
  const controller=new AbortController();const api=createRisksApi(()=>new Promise(()=>{}));
  const pending=api.getAlertPage({signal:controller.signal});controller.abort();
  await assert.rejects(pending,e=>e.name==='AbortError');
});
test('lost inspection response retries with same key and body',async()=>{
  const {payload}=inspectionPayload(form);let attempts=0;const requests=[];
  const api=createRisksApi(async(_,o)=>{requests.push([o.headers['Idempotency-Key'],o.body]);if(++attempts===1)throw Error('lost response');return response({...payload,inspection_id:1},201);});
  await assert.rejects(api.createInspection(payload,options),e=>e.status===0);
  assert.equal((await api.createInspection(payload,options)).inspection_id,1);
  assert.deepEqual(requests[0],requests[1]);
});
test('preview supports pagination and replay',async()=>{
  const preview=createPreviewClient();const {payload}=inspectionPayload(form);
  const first=await preview.createInspection(payload,options);assert.deepEqual(await preview.createInspection(payload,options),first);
  const page=await preview.getAlertPage({limit:2});assert.equal(page.items.length,2);assert.ok(page.next_before_id);
  const next=await preview.getAlertPage({limit:2,beforeId:page.next_before_id});assert.ok(next.items.every(a=>a.alert_id<page.next_before_id));
  assert.equal((await preview.getAlerts()).length,5);
});

test('round 2: auth status survives empty, non-JSON and stalled bodies for every endpoint',async()=>{
  const {payload}=inspectionPayload(form);
  const invoke=[api=>api.getAlertPage(),api=>api.getAlerts(),api=>api.createInspection(payload,options),api=>api.updateAlertStatus(1,{status:'resolved'})];
  for(const status of [401,403])for(const make of [()=>new Response(null,{status}),()=>new Response('not JSON or private details',{status}),()=>({status,ok:false,json:()=>new Promise(()=>{})})])for(const call of invoke){
    const api=createRisksApi(async()=>make(),{timeoutMs:20});
    await assert.rejects(call(api),e=>e.status===status&&e.code!=='timeout'&&!e.message.includes('private'));
  }
});
test('round 2: rejected auth body is cancelled without reading or waiting',async()=>{
  let read=false,cancelled=false;
  const api=createRisksApi(async()=>({status:403,ok:false,body:{cancel(){cancelled=true;return new Promise(()=>{});}},json(){read=true;return new Promise(()=>{});}}),{timeoutMs:20});
  await assert.rejects(api.getAlertPage(),e=>e.status===403);
  assert.equal(read,false);assert.equal(cancelled,true);
});
test('round 2: pending R10 numeric contract keeps JS safe-integer guard',async()=>{
  const max=Number.MAX_SAFE_INTEGER;
  assert.equal(inspectionPayload({...form,unit_id:String(max),usage_days_since_service:String(max)}).payload.unit_id,max);
  for(const n of [max+1,-1,1.5])assert.ok(inspectionPayload({...form,unit_id:String(n)}).errors.unit_id);
  const row={...sampleAlerts[0],alert_id:max};
  assert.equal((await createRisksApi(async()=>response({items:[row],next_before_id:null})).getAlertPage()).items[0].alert_id,max);
  for(const n of [max+1,-1,1.5]){
    const api=createRisksApi(async()=>response({items:[{...row,alert_id:n}],next_before_id:null}));
    await assert.rejects(api.getAlertPage(),e=>e.status===0);
    await assert.rejects(api.updateAlertStatus(n,{status:'resolved'}),e=>e.status===422);
  }
});
