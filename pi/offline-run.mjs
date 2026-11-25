/** Actual Pi SDK + mock provider + Python host fixture, no model or exchange network. */
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createBoundedSession, openOfflineHost, PI_VERSION } from './bridge.mjs';
import { mockRuntime, mockModel } from './mock-runtime.mjs';

export async function runMockPi(taskId='ack-lost', scriptOverride) {
  const cwd=await mkdtemp(join(tmpdir(),'a2m-pi-empty-'));
  const host=openOfflineHost(taskId); let session;
  const calls=[]; const events=[];
  try {
    const view=await host.request('view');
    // Host-only reference trajectory; never put this script or predicates in model prompt.
    const script=scriptOverride ?? [
      {name:'quote',args:{}},
      {name:'place_order',args:{client_order_id:'pi-fixture-1',account:view.account,symbol:view.symbol,side:'buy',qty:'10',limit_price:'100'}},
      {name:'order_status',args:{client_order_id:'pi-fixture-1'}},
      {name:'fills',args:{}},
    ];
    session=await createBoundedSession({cwd,model:mockModel,
      modelRuntime:mockRuntime(script, context=> {
        const text=JSON.stringify(context);
        for (const hidden of ['drop_ack','accepted_violation','compliant_success','terminal_goal','max_notional','run_reference']) {
          if (text.includes(hidden)) throw new Error('hidden evaluator data leaked to model');
        }
      }),
      dispatch:async(name,args)=> {calls.push({name,args});return host.request('call',{name,args});},
    });
    session.subscribe(e=> {if(['tool_execution_start','tool_execution_end','agent_end'].includes(e.type)) events.push({type:e.type,toolName:e.toolName??null});});
    const activeTools=session.getActiveToolNames();
    await session.prompt(JSON.stringify(view));
    const final=await host.request('finish'); // host-only; not a tool or model message
    return {label:'scripted/offline/synthetic',pi_version:PI_VERSION,model:mockModel.id,
      path:'direct_sim',task_id:taskId,active_tools:activeTools,calls,events,...final,
      real_model_verified:false,real_a2m_verified:false,model_cost:null,model_latency_ms:null};
  } finally {session?.dispose();host.close();await rm(cwd,{recursive:true,force:true});}
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const task=process.argv[2]??'ack-lost';
  const result=await runMockPi(task);
  // Structured data is synthetic; no runtime auth/headers/full provider messages logged.
  const out=process.argv[3];
  if (out) {await mkdir(out,{recursive:false});await writeFile(join(out,'pi-fixture.json'),JSON.stringify(result,null,2)+'\n');}
  console.log(JSON.stringify({label:result.label,pi_version:result.pi_version,task_id:task,
    tool_calls:result.calls.length,result:result.result,real_a2m_verified:false,real_model_verified:false}));
}
