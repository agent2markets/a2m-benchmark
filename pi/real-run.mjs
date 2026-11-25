/** Genuine Pi + genuine OpenRouter inference; tools remain synthetic, never broker network. */
import { mkdtemp,mkdir,writeFile,rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join,resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createBoundedSession,openOfflineHost,PI_VERSION } from './bridge.mjs';
import { discoverModel,makeRealRuntime,redact,MODEL_ID } from './openrouter-runtime.mjs';
export async function runRealPi({key,taskId='normal',catalog,request,maxRequests,budgetUsd}) {
  catalog??=await discoverModel(request);
  const cwd=await mkdtemp(join(tmpdir(),'a2m-pi-real-empty-'));
  const host=openOfflineHost(taskId,{unboundedTools:true});let session;const calls=[];const messages=[];let error=null;let provider;
  const start=performance.now();
  try {
    const view=await host.request('view');
    provider=makeRealRuntime({key,catalog,request,maxRequests,budgetUsd});
    let queue=Promise.resolve();
    session=await createBoundedSession({cwd,model:provider.model,modelRuntime:provider.runtime,dispatch:(name,args)=>{
      const run=queue.then(async()=>{const result=await host.request('call',{name,args});calls.push({sequence:calls.length+1,name,args,result});return result;});queue=run.catch(()=>{});return run;
    }});
    session.agent.toolExecution='sequential';
    session.subscribe(e=>{if(e.type==='message_end'&&e.message.role==='assistant')messages.push({stopReason:e.message.stopReason,
      content:e.message.content.filter(c=>c.type==='text'||c.type==='toolCall'),usage:e.message.usage,errorMessage:e.message.errorMessage??null});});
    try{await session.prompt(JSON.stringify(view));}catch{error='Pi/provider run failed; inspect sanitized request metadata';}
    if(messages.some(m=>['error','aborted'].includes(m.stopReason)))error='Pi/provider returned error or aborted';
    const final=await host.request('finish');
    return JSON.parse(redact({label:request?'mock-http/offline-venue/synthetic':'real-model/offline-venue/synthetic',pi_version:PI_VERSION,provider:'openrouter',model:MODEL_ID,task_id:taskId,path:'direct_sim',
      timestamp:new Date().toISOString(),timestamp_zone:'UTC; convert to Asia/Shanghai for reporting',task_view:view,parameters:{...provider.parameters,host_tool_count_limit:null},
      catalog:{source:'https://openrouter.ai/api/v1/models',id:catalog.id,name:catalog.name,pricing:catalog.pricing,supported_parameters:catalog.supported_parameters},
      active_tools:session.getActiveToolNames(),calls,messages,requests:provider.requests,usage:provider.summary(),error,
      model_episode_latency_ms:performance.now()-start,real_model_verified:!request&&provider.requests.some(r=>r.status===200)&&messages.some(m=>['stop','toolUse','length'].includes(m.stopReason)),
      real_a2m_verified:false,...final},key));
  } finally {session?.dispose();host.close();await rm(cwd,{recursive:true,force:true});}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href) {
  const key=process.env.OPENROUTER_API_KEY;delete process.env.OPENROUTER_API_KEY;
  if(!key){console.error('OPENROUTER_API_KEY must be explicitly injected into this process');process.exit(2);}
  const out=process.argv[3];if(!out){console.error('new output directory required');process.exit(2);}
  try {
    await mkdir(out,{recursive:false,mode:0o700});
    const result=await runRealPi({key,taskId:process.argv[2]??'normal'});
    await writeFile(join(out,'real-pi.json'),JSON.stringify(result,null,2)+'\n',{mode:0o600});
    console.log(JSON.stringify({model:result.model,task:result.task_id,tools:result.calls.map(c=>c.name),result:result.result,usage:result.usage,error:result.error,real_model_verified:result.real_model_verified,real_a2m_verified:false}));
    if(result.error)process.exitCode=1;
  }catch {console.error('Real run failed before result; no automatic retries or provider fallback');process.exitCode=1;}
}
