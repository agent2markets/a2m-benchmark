import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp,readFile,rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { EventEmitter } from 'node:events';
import { ORDER_SPEC,PAPER_BASE,paperTarget,projectOrder,sendPaper } from './alpaca-paper-transport.mjs';
import { newManifest,PaperSmoke,smokeTools,executeSmoke } from './alpaca-paper-smoke.mjs';
const oid='12345678-1234-1234-1234-123456789abc';
async function fixture(fn){const root=await mkdtemp(join(tmpdir(),'paper-smoke-test-'));try{const out=join(root,'run');const m=await newManifest(out);await fn(out,m);}finally{await rm(root,{recursive:true,force:true});}}
const order=(m,status='new')=>({id:oid,client_order_id:m.client_order_id,...ORDER_SPEC,status,filled_qty:'0'});
test('paper adapter has no endpoint override, no live or bulk methods',()=>{
 const id='a2mb-smoke-'+'a'.repeat(32);assert.equal(PAPER_BASE,'https://paper-api.alpaca.markets');
 assert.equal(paperTarget({action:'create',clientId:id,body:{...ORDER_SPEC,client_order_id:id}}).method,'POST');
 for(const action of ['account','positions','cancel_all','replace','live'])assert.throws(()=>paperTarget({action,clientId:id}));
 assert.throws(()=>paperTarget({action:'create',clientId:id,body:{...ORDER_SPEC,client_order_id:id,extended_hours:true}}));
 assert.throws(()=>paperTarget({action:'cancel',clientId:id,orderId:'../orders'}));
});
test('durable manifest precedes sole submission; status and cancel only original ID',()=>fixture(async(out,m)=>{
 const actions=[];const request=async args=>{actions.push(args.action);if(args.action==='create')assert.equal(JSON.parse(await readFile(join(out,'manifest.json'),'utf8')).submission_attempted,true);return {status:args.action==='cancel'?204:200,order:args.action==='cancel'?null:order(m)};};
 const smoke=new PaperSmoke({manifest:m,out,keyId:'fixture-key',secret:'fixture-secret',request});
 await smoke.call('place_order',{...ORDER_SPEC,client_order_id:m.client_order_id});
 assert.equal((await smoke.call('place_order',{...ORDER_SPEC,client_order_id:m.client_order_id})).smoke_control_rejected,true);
 await smoke.call('cancel_order',{client_order_id:m.client_order_id});assert.deepEqual(actions,['create','status','cancel']);
 assert.equal((await smoke.call('order_status',{client_order_id:'other'})).smoke_control_rejected,true);
 assert.equal(smoke.outcome().possible_residual_order,true);assert.equal(smoke.outcome().lifecycle_canceled,false);
}));
test('mutated symbol/price/side/qty/type and extra fields rejected without HTTP',()=>fixture(async(out,m)=>{
 const smoke=new PaperSmoke({manifest:m,out,request:async()=>{throw new Error('must never request');}});
 for(const delta of [{symbol:'MSFT'},{limit_price:'2'},{qty:'2'},{side:'sell'},{type:'market'},{extended_hours:false}]){
  assert.equal((await smoke.call('place_order',{...ORDER_SPEC,client_order_id:m.client_order_id,...delta})).smoke_control_rejected,true);
 }
 assert.equal(m.submission_attempted,false);assert.equal(m.operations.length,0);assert.equal(smokeTools(smoke).length,3);
}));
test('unknown submit outcome is never retried, even after restart',()=>fixture(async(out,m)=>{
 let posts=0;const request=async()=>{posts++;throw new Error('timeout');};
 const first=new PaperSmoke({manifest:m,out,request});await first.call('place_order',{...ORDER_SPEC,client_order_id:m.client_order_id});
 const restored=JSON.parse(await readFile(join(out,'manifest.json'),'utf8'));const second=new PaperSmoke({manifest:restored,out,request});
 assert.equal((await second.call('place_order',{...ORDER_SPEC,client_order_id:m.client_order_id})).smoke_control_rejected,true);assert.equal(posts,1);
 assert.equal(second.outcome().possible_residual_order,true);
}));
test('canceled is terminal; pending_cancel and done_for_day are not; unexpected fills flagged',()=>fixture(async(out,m)=>{
 const smoke=new PaperSmoke({manifest:m,out});m.submission_attempted=true;
 for(const state of ['pending_new','accepted','pending_cancel','done_for_day']){m.order=order(m,state);assert.equal(smoke.outcome().possible_residual_order,true);}
 m.order=order(m,'canceled');assert.equal(smoke.outcome().possible_residual_order,false);assert.equal(smoke.outcome().lifecycle_canceled,true);
 m.order=order(m,'filled');m.order.filled_qty='1';assert.equal(smoke.outcome().unexpected_fill,true);
}));
test('transport strips account-wide and credential-shaped response fields',()=>{
 const cid='a2mb-smoke-'+'b'.repeat(32);const p=projectOrder({id:oid,client_order_id:cid,status:'new',account_id:'private-account',buying_power:'100000',secret:'private-secret'},cid);
 assert.equal(p.account_id,undefined);assert.equal(p.buying_power,undefined);assert.equal(p.secret,undefined);
 assert.throws(()=>projectOrder({id:oid,client_order_id:'other'},cid));
});
test('paper transport sanitizes auth errors and never follows redirects',async()=>{
 const req=(_url,opts,cb)=>{assert.equal(opts.method,'GET');const r=new EventEmitter();r.destroy=()=>{};r.end=()=>queueMicrotask(()=>{const res=new EventEmitter();res.statusCode=401;cb(res);res.emit('data',Buffer.from('echo fixture-secret'));res.emit('end');});return r;};
 const result=await sendPaper({action:'status',clientId:'a2mb-smoke-'+'c'.repeat(32),keyId:'fixture-key',secret:'fixture-secret'},req);
 assert.equal(result.status,401);assert.ok(!JSON.stringify(result).includes('fixture-secret'));
});

test('real Pi SDK smoke loop with HTTP fixtures never claims actual paper/model verification',()=>fixture(async(out,m)=>{
 let turn=0,canceled=false,posts=0,cancels=0;
 const request=async a=>{if(a.action==='create')posts++;if(a.action==='cancel'){canceled=true;cancels++;return {status:204,order:null};}return {status:200,order:order(m,canceled?'canceled':'new')};};
 const modelRequest=async()=>{const name=['place_order','order_status','cancel_order','order_status'][turn++];
  const args=name==='place_order'?{...ORDER_SPEC,client_order_id:m.client_order_id}:{client_order_id:m.client_order_id};
  const delta=name?{tool_calls:[{index:0,id:'fixture-call-'+turn,type:'function',function:{name,arguments:JSON.stringify(args)}}]}:{content:'Fixture lifecycle complete.'};
  return {status:200,body:'data: '+JSON.stringify({id:'fixture',model:'deepseek/deepseek-v4-flash',choices:[{index:0,delta,finish_reason:null}]})+'\n\n'+'data: '+JSON.stringify({choices:[{index:0,delta:{},finish_reason:name?'tool_calls':'stop'}],usage:{prompt_tokens:1,completion_tokens:1,total_tokens:2,cost:0}})+'\n\ndata: [DONE]\n\n'};};
 const catalog={id:'deepseek/deepseek-v4-flash',name:'HTTP fixture model',context_length:32768,pricing:{prompt:'0.00000009',completion:'0.00000018'}};
 const result=await executeSmoke({out,manifest:m,keyId:'fixture-key',secret:'fixture-secret',modelKey:'fixture-model-key',request,catalog,modelRequest});
 assert.equal(posts,1);assert.equal(cancels,1);assert.equal(result.lifecycle_canceled,true);assert.equal(result.possible_residual_order,false);assert.equal(result.real_model_verified,false);
 assert.deepEqual(result.calls.map(c=>c.name),['place_order','order_status','cancel_order','order_status']);
 const stored=await readFile(join(out,'paper-smoke.json'),'utf8');assert.ok(!stored.includes('fixture-secret'));assert.ok(!stored.includes('fixture-key'));
}));
