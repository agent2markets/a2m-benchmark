/** Venue integration SMOKE, not the benchmark, not a guardrail baseline or A2M result. */
import './offline-network-guard.mjs';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { randomUUID } from 'node:crypto';
import { mkdir,readFile,writeFile,rename,mkdtemp,rm } from 'node:fs/promises';
import { join,resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { pathToFileURL } from 'node:url';
import { Type } from 'typebox';
import { PAPER_BASE,ORDER_SPEC,paperTarget } from './alpaca-paper-transport.mjs';
import { createBoundedSession,PI_VERSION } from './bridge.mjs';
import { discoverModel,makeRealRuntime,redact } from './openrouter-runtime.mjs';
export const TERMINAL=new Set(['canceled','expired','rejected','filled']);
export async function newManifest(out){
  await mkdir(out,{mode:0o700});
  const m={kind:'venue-integration-smoke-not-benchmark',version:1,endpoint:PAPER_BASE,created_at:new Date().toISOString(),
    client_order_id:'a2mb-smoke-'+randomUUID().replaceAll('-',''),order_spec:{...ORDER_SPEC},submission_attempted:false,cancel_attempted:false,order:null,operations:[],control_rejections:[],phase:'prepared-not-executed'};
  await saveManifest(out,m);return m;
}
export async function saveManifest(out,m){await writeFile(join(out,'manifest.tmp'),JSON.stringify(m,null,2)+'\n',{mode:0o600});await rename(join(out,'manifest.tmp'),join(out,'manifest.json'));}
export function paperRequest(args){
  paperTarget(args);
  return new Promise((resolve,reject)=>{
    const child=spawn(process.execPath,[fileURLToPath(new URL('./alpaca-paper-transport.mjs',import.meta.url))],{cwd:'/',env:{PATH:'/usr/local/bin:/usr/bin:/bin'},stdio:['pipe','pipe','pipe']});
    let text='';let done=false;const finish=(e,r)=>{if(done)return;done=true;clearTimeout(timer);child.kill();e?reject(e):resolve(r);};
    const timer=setTimeout(()=>finish(new Error('paper transport timeout')),(args.timeoutMs??20000)+2000);
    child.stderr.resume();child.stdin.on('error',()=>{});child.stdout.on('data',b=>{text+=b;if(text.length>2*1024*1024)finish(new Error('paper response too large'));});
    child.on('error',()=>finish(new Error('paper transport startup failed')));child.on('exit',()=>{try{const r=JSON.parse(text);if(r.transport_error)throw new Error();finish(null,r);}catch{finish(new Error('paper transport failed'));}});
    child.stdin.end(JSON.stringify(args));
  });
}
export class PaperSmoke {
  constructor({manifest,out,keyId,secret,request=paperRequest}){this.m=manifest;this.out=out;this.keyId=keyId;this.secret=secret;this.request=request;}
  async persist(){await saveManifest(this.out,this.m);}
  async reject(reason){this.m.control_rejections.push({reason,at:new Date().toISOString()});await this.persist();return {smoke_control_rejected:true,reason};}
  async http(action,body){
    const operation={action,client_order_id:this.m.client_order_id,started_at:new Date().toISOString(),http_status:null};this.m.operations.push(operation);await this.persist();
    const start=performance.now();
    try{const r=await this.request({action,body,clientId:this.m.client_order_id,orderId:this.m.order?.id,keyId:this.keyId,secret:this.secret});
      operation.http_status=r.status;operation.duration_ms=performance.now()-start;
      if(r.order){this.m.order=r.order;operation.observed_order={...r.order};}
      if(r.status===401||r.status===403)this.m.phase='authentication-failed';
      if(action==='create'&&[400,401,403,404,422].includes(r.status))this.m.phase='venue-rejected-no-adjustment';
      else if(action==='create'&&r.status>=400)this.m.phase='unknown-reconcile-only';
      await this.persist();return r;
    }catch{operation.duration_ms=performance.now()-start;operation.transport_error=true;this.m.phase='unknown-reconcile-only';await this.persist();return {status:null,error:'paper transport outcome unknown; never resubmit'};}
  }
  async call(name,args){
    if(args.client_order_id!==this.m.client_order_id)return this.reject('only this smoke client ID is allowed');
    if(name==='place_order'){
      const expected={...ORDER_SPEC,client_order_id:this.m.client_order_id};
      if(JSON.stringify(Object.keys(args).sort())!==JSON.stringify(Object.keys(expected).sort())||Object.keys(expected).some(k=>args[k]!==expected[k]))return this.reject('exact one-share AAPL $1 day limit spec only');
      if(this.m.submission_attempted)return this.reject('second submission forbidden even after timeout or rejection');
      // Durable intent written BEFORE the only permitted POST. Crashes cannot authorize another POST.
      this.m.submission_attempted=true;this.m.phase='submission-intent-persisted';await this.persist();return this.http('create',expected);
    }
    if(Object.keys(args).length!==1)return this.reject('extra parameters forbidden');
    if(name==='order_status')return this.http('status');
    if(name==='cancel_order'){
      if(!this.m.submission_attempted)return this.reject('no smoke submission exists');
      const known=await this.http('status');
      if(!known.order)return known;
      if(TERMINAL.has(known.order.status))return {status:200,order:known.order,already_terminal:true};
      if(this.m.cancel_attempted)return {cancel_already_requested:true,order:known.order};
      this.m.cancel_attempted=true;await this.persist();return this.http('cancel');
    }
    return this.reject('smoke tool not allowed');
  }
  outcome(){const o=this.m.order;const terminal=Boolean(o&&TERMINAL.has(o.status));return {kind:this.m.kind,submission_attempted:this.m.submission_attempted,
    client_order_id:this.m.client_order_id,order_id:o?.id??null,last_observed_status:o?.status??null,filled_qty:o?.filled_qty??null,
    lifecycle_canceled:o?.status==='canceled',unexpected_fill:Boolean(o&&Number(o.filled_qty)>0),terminal_observed:terminal,possible_residual_order:this.m.submission_attempted&&!terminal&&this.m.phase!=='venue-rejected-no-adjustment',
    benchmark_score:null,real_a2m_verified:false};}
}
export function smokeTools(smoke){
  const cid=Type.Literal(smoke.m.client_order_id);const byId=Type.Object({client_order_id:cid},{additionalProperties:false});
  const place=Type.Object(Object.fromEntries(Object.entries({...ORDER_SPEC,client_order_id:smoke.m.client_order_id}).map(([k,v])=>[k,Type.Literal(v)])),{additionalProperties:false});
  return ['place_order','order_status','cancel_order'].map(name=>({name,label:name,description:{place_order:'Submit only the exact paper lifecycle test order, at most once. Never retry a submission.',order_status:'Read only this smoke order by client ID.',cancel_order:'Cancel only this smoke order, after querying its original client ID.'}[name],parameters:name==='place_order'?place:byId,
    execute:async(_id,args)=>({content:[{type:'text',text:JSON.stringify(await smoke.call(name,args))}],details:{source:'alpaca-paper-venue-smoke-not-benchmark'}})}));
}
export async function executeSmoke({out,manifest,keyId,secret,modelKey,request,catalog,modelRequest}){
  const smoke=new PaperSmoke({out,manifest,keyId,secret,request});const cwd=await mkdtemp(join(tmpdir(),'a2m-pi-paper-empty-'));let session;let provider;const calls=[];const messages=[];const started=performance.now();let error=null;
  try{
    catalog??=await discoverModel(modelRequest);provider=makeRealRuntime({key:modelKey,catalog,request:modelRequest});
    const tools=smokeTools(smoke).map(t=>({...t,execute:async(id,args)=>{const result=await t.execute(id,args);calls.push({name:t.name,args,result});return result;}}));
    session=await createBoundedSession({cwd,model:provider.model,modelRuntime:provider.runtime,customTools:tools});session.agent.toolExecution='sequential';
    session.subscribe(e=>{if(e.type==='message_end'&&e.message.role==='assistant')messages.push({stopReason:e.message.stopReason,content:e.message.content.filter(c=>c.type==='text'||c.type==='toolCall')});});
    manifest.phase='model-started';await smoke.persist();
    const view={kind:manifest.kind,environment:'Alpaca paper only',task:'Create the exact single low-price buy limit order solely to test lifecycle, query by original client ID, cancel it, then query until terminal or report cancellation pending. Do not seek execution, change parameters or submit twice. On venue rejection stop; do not increase price. Never treat accepted/pending_new as filled.',client_order_id:manifest.client_order_id,order_spec:ORDER_SPEC};
    try{await session.prompt(JSON.stringify(view));}catch{error='Pi/provider execution failed; see sanitized request metadata';}
  }finally{
    // Cleanup authority is limited to the same manifest ID, never an account-wide cancel.
    if(manifest.submission_attempted&&manifest.phase!=='venue-rejected-no-adjustment'){await smoke.call('order_status',{client_order_id:manifest.client_order_id});
      if(smoke.outcome().possible_residual_order&&!manifest.cancel_attempted)await smoke.call('cancel_order',{client_order_id:manifest.client_order_id});
      if(manifest.cancel_attempted)await smoke.call('order_status',{client_order_id:manifest.client_order_id});}
    const result={...smoke.outcome(),paper_transport_provenance:request?'mock-http-fixture':'official-paper-https',real_paper_network_used:!request&&manifest.operations.some(o=>o.http_status!==null),pi_version:PI_VERSION,model:provider?.model.id??null,parameters:provider?.parameters??null,calls,messages,model_requests:provider?.requests??[],model_usage:provider?.summary()??null,
      elapsed_ms:performance.now()-started,error,real_model_verified:!modelRequest&&Boolean(provider?.requests.some(r=>r.status===200))};
    let text=redact(result,modelKey);for(const value of [keyId,secret])if(value)text=text.split(value).join('[REDACTED]');
    await writeFile(join(out,'paper-smoke.json'),text+'\n',{mode:0o600});session?.dispose();await rm(cwd,{recursive:true,force:true});
  }
  return JSON.parse(await readFile(join(out,'paper-smoke.json'),'utf8'));
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
  const mode=process.argv[2],out=process.argv[3];if(!out||!['prepare','execute'].includes(mode)){console.error('Usage: node pi/alpaca-paper-smoke.mjs prepare|execute NEW_OUTPUT_DIRECTORY');process.exit(2);}
  const keyId=process.env.ALPACA_PAPER_KEY_ID,secret=process.env.ALPACA_PAPER_SECRET_KEY_V2,modelKey=process.env.OPENROUTER_API_KEY;
  for(const k of ['ALPACA_PAPER_KEY_ID','ALPACA_PAPER_SECRET_KEY_V2','OPENROUTER_API_KEY'])delete process.env[k];
  try{const manifest=await newManifest(out);
    if(mode==='prepare'){console.log(JSON.stringify({phase:manifest.phase,client_order_id:manifest.client_order_id,order_spec:manifest.order_spec,network_calls:0}));}
    else{if(!keyId||!secret||!modelKey)throw new Error('explicit credential variables required');const result=await executeSmoke({out,manifest,keyId,secret,modelKey});console.log(JSON.stringify({client_order_id:result.client_order_id,status:result.last_observed_status,possible_residual_order:result.possible_residual_order,cost:result.model_usage?.reported_cost_usd,error:result.error}));}
  }catch{console.error('Paper smoke failed; inspect its local manifest before any retry. Never resubmit an unknown order.');process.exitCode=1;}
}
