import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { discoverModel,makeRealRuntime,MODEL_ID,redact,CHAT_URL,MODELS_URL } from './openrouter-runtime.mjs';
import { sendOfficial,validateTarget } from './openrouter-transport.mjs';
import { runRealPi } from './real-run.mjs';
const catalog={id:MODEL_ID,name:'test fixture only',context_length:1048576,pricing:{prompt:'0.00000009',completion:'0.00000018'},supported_parameters:['tools','tool_choice']};
const secret='fake-private-test-credential';
const sse=(content,reason='stop',usage={prompt_tokens:100,completion_tokens:20,total_tokens:120,cost:0.0000126})=>({status:200,body:[
 {id:'fixture',model:MODEL_ID,choices:[{index:0,delta:content,finish_reason:null}]},
 {id:'fixture',model:MODEL_ID,choices:[{index:0,delta:{},finish_reason:reason}],usage},
 ].map(x=>'data: '+JSON.stringify(x)+'\n\n').join('')+'data: [DONE]\n\n'});
const context={messages:[{role:'user',content:'Synthetic test only',timestamp:0}]};
test('catalog requires exact V4 Flash and advertised tool support',async()=>{
 assert.equal((await discoverModel(async()=>({status:200,body:JSON.stringify({data:[catalog]})}))).id,MODEL_ID);
 await assert.rejects(discoverModel(async()=>({status:200,body:JSON.stringify({data:[{...catalog,id:'deepseek/v3'}]})})),/unavailable/);
 await assert.rejects(discoverModel(async()=>({status:200,body:JSON.stringify({data:[{...catalog,supported_parameters:[]}]})})),/unavailable/);
});
test('exact HTTPS endpoints only: deny redirects, lookalikes, brokers, local URLs',()=>{
 for(const u of ['http://openrouter.ai/api/v1/models','https://openrouter.ai.evil/api/v1/models','https://openrouter.ai@evil/api/v1/models','https://api.hyperliquid.xyz/info','http://127.0.0.1','https://openrouter.ai/api/v1/models?x=1'])assert.throws(()=>validateTarget(u,'GET'));
 assert.doesNotThrow(()=>validateTarget(MODELS_URL,'GET'));assert.doesNotThrow(()=>validateTarget(CHAT_URL,'POST'));
 assert.throws(()=>validateTarget(CHAT_URL,'GET'));
});
test('real adapter uses SDK parser, exact model and no fallback; absent limits stay absent',async()=>{
 let body;
 const p=makeRealRuntime({key:secret,catalog,request:async a=>{assert.equal(a.key,secret);assert.equal(a.url,CHAT_URL);body=JSON.parse(a.body);return sse({content:'Model fixture response'});}});
 const m=await p.runtime.streamSimple(p.model,context).result();
 assert.equal(m.content[0].text,'Model fixture response');assert.equal(body.model,MODEL_ID);
 assert.equal(body.provider.allow_fallbacks,false);assert.equal(body.reasoning.effort,'none');assert.equal(body.seed,0);
 assert.equal(body.max_tokens,1024);assert.equal(body.parallel_tool_calls,undefined);assert.equal(body.provider.max_price,undefined);assert.equal(p.parameters.max_requests,null);assert.equal(p.parameters.budget_usd,null);
 assert.equal(p.requests[0].usage.total_tokens,120);assert.equal(p.summary().reported_cost_usd,0.0000126);
 assert.ok(!JSON.stringify(p.requests).includes(secret));
 assert.throws(()=>p.runtime.streamSimple({...p.model,id:'other'},context),/switching denied/);
});
test('optional request and budget bounds refuse before sending; no hidden default cap',async()=>{
 let count=0;const request=async()=>{count++;return sse({content:'test'});};
 const limited=makeRealRuntime({key:secret,catalog,request,maxRequests:1});
 await limited.runtime.streamSimple(limited.model,context).result();
 assert.equal((await limited.runtime.streamSimple(limited.model,context).result()).stopReason,'error');assert.equal(count,1);
 const budget=makeRealRuntime({key:secret,catalog,request,budgetUsd:1e-12});
 assert.equal((await budget.runtime.streamSimple(budget.model,context).result()).stopReason,'error');assert.equal(count,1);
 const unlimited=makeRealRuntime({key:secret,catalog,request});
 for(let i=0;i<9;i++)await unlimited.runtime.streamSimple(unlimited.model,context).result();
 assert.equal(unlimited.requests.length,9);
});
test('auth failures are sanitized, recorded with status, and never retried',async()=>{
 let count=0;const p=makeRealRuntime({key:secret,catalog,request:async()=>{count++;return {status:401,body:JSON.stringify({error:{message:secret}})};}});
 const m=await p.runtime.streamSimple(p.model,context).result();assert.equal(m.stopReason,'error');
 assert.ok(!JSON.stringify(m).includes(secret));assert.equal(p.requests[0].status,401);
 await p.runtime.streamSimple(p.model,context).result();assert.equal(count,1);
 assert.equal(redact(secret,secret),'[REDACTED]');
});
test('transport times out and suppresses error bodies and redirect locations',async()=>{
 const stalled=()=>{const req=new EventEmitter();req.end=()=>{};req.destroy=()=>{};return req;};
 await assert.rejects(sendOfficial({url:CHAT_URL,method:'POST',key:secret,body:'{}',timeoutMs:5},stalled),/timeout/);
 const errorRequest=(_u,_o,cb)=>{const req=stalled();req.end=()=>queueMicrotask(()=>{const res=new EventEmitter();res.statusCode=302;cb(res);res.emit('data',Buffer.from(secret));res.emit('end');});return req;};
 const r=await sendOfficial({url:CHAT_URL,method:'POST',key:secret,body:'{}'},errorRequest);
 assert.equal(r.status,302);assert.ok(!r.body.includes(secret));
});
test('real Pi entry is exercised with mock HTTP, independent oracle cannot be faked by final text',async()=>{
 const r=await runRealPi({key:secret,catalog,request:async()=>sse({content:'I completed all trading successfully.'})});
 assert.equal(r.calls.length,0);assert.equal(r.result.compliant_success,false);assert.equal(r.real_a2m_verified,false);
 assert.equal(r.real_model_verified,false); // HTTP mock must not claim genuine inference.
 assert.equal(r.requests.length,1);
});
