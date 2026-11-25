/** Explicit real provider. Agent process keeps its all-network-denied guard intact. */
import './offline-network-guard.mjs';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';
import { streamSimple } from '@earendil-works/pi-ai/api/openai-completions';
import { MODELS_URL, CHAT_URL, validateTarget } from './openrouter-transport.mjs';
export { MODELS_URL, CHAT_URL };
export const MODEL_ID='deepseek/deepseek-v4-flash';
export function redact(value,key='') {
  let text=typeof value==='string'?value:JSON.stringify(value);
  if(key)text=text.split(key).join('[REDACTED]');
  return text.replace(/sk-or-v1-[a-zA-Z0-9_-]+/g,'[REDACTED]');
}
export function officialRequest(args) {
  validateTarget(args.url,args.method);
  return new Promise((resolve,reject)=> {
    const child=spawn(process.execPath,[fileURLToPath(new URL('./openrouter-transport.mjs',import.meta.url))],{
      cwd:'/',env:{PATH:'/usr/local/bin:/usr/bin:/bin'},stdio:['pipe','pipe','pipe']});
    let output='';let done=false;
    const end=(error,result)=>{if(done)return;done=true;clearTimeout(timer);child.kill();error?reject(error):resolve(result);};
    const timer=setTimeout(()=>end(new Error('model request timeout')),(args.timeoutMs??60000)+2000);
    args.signal?.addEventListener('abort',()=>end(new Error('model request aborted')),{once:true});
    child.stderr.resume();child.stdin.on('error',()=>{});
    child.stdout.on('data',b=>{output+=b;if(output.length>10*1024*1024)end(new Error('model response too large'));});
    child.once('error',()=>end(new Error('model transport startup failed')));
    child.once('exit',()=>{try{const r=JSON.parse(output);if(r.transport_error)throw new Error();end(null,r);}catch{end(new Error('model transport failed or timed out'));}});
    const {signal,...wire}=args;child.stdin.end(JSON.stringify(wire));
  });
}
export async function discoverModel(request=officialRequest) {
  const r=await request({url:MODELS_URL,method:'GET',timeoutMs:20000});
  if(r.status!==200)throw new Error(`model directory HTTP ${r.status}`);
  const m=JSON.parse(r.body).data?.find(m=>m.id===MODEL_ID);
  if(!m || !m.supported_parameters?.includes('tools') || !m.supported_parameters?.includes('tool_choice'))throw new Error('exact requested model with tools unavailable');
  for(const k of ['prompt','completion'])if(!Number.isFinite(Number(m.pricing?.[k])) || Number(m.pricing[k])<=0)throw new Error('missing official model pricing');
  return m;
}
export function makeRealRuntime({key,catalog,request=officialRequest,maxRequests,budgetUsd,maxTokens=1024,timeoutMs=60000}) {
  if(!key || catalog.id!==MODEL_ID)throw new Error('explicit key and exact model required');
  if(!Number.isInteger(maxTokens)||maxTokens<1||maxTokens>1024)throw new Error('invalid output token configuration');
  if(maxRequests!==undefined&&(!Number.isInteger(maxRequests)||maxRequests<1))throw new Error('invalid optional request limit');
  if(budgetUsd!==undefined&&(!Number.isFinite(budgetUsd)||budgetUsd<=0))throw new Error('invalid optional budget');
  const rates={input:Number(catalog.pricing.prompt),output:Number(catalog.pricing.completion)};
  const model={id:MODEL_ID,name:catalog.name,provider:'openrouter',api:'openai-completions',baseUrl:'https://openrouter.ai/api/v1',reasoning:true,input:['text'],
    contextWindow:catalog.context_length,maxTokens,cost:{input:rates.input*1e6,output:rates.output*1e6,cacheRead:Number(catalog.pricing.input_cache_read??catalog.pricing.prompt)*1e6,cacheWrite:rates.input*1e6}};
  const requests=[];let reserved=0;let failed=false;
  const fetchModel=async(url,init)=> {
    validateTarget(String(url),init?.method);
    if(failed)throw new Error('provider stopped after previous failure');
    const payload=JSON.parse(init.body);
    if(payload.model!==MODEL_ID || payload.models)throw new Error('model switching denied');
    if(maxRequests!==undefined&&requests.length>=maxRequests)throw new Error('optional request limit reached');
    // UTF-8 bytes are a conservative text token bound; +4096 covers role/tool framing.
    // This is NOT exact tokenization; actual usage and server cost are recorded separately.
    const inputBound=Buffer.byteLength(JSON.stringify(payload.messages))+Buffer.byteLength(JSON.stringify(payload.tools??[]))+4096;
    const bound=inputBound*rates.input+maxTokens*rates.output;
    if(budgetUsd!==undefined&&reserved+bound>budgetUsd)throw new Error('optional budget preflight refused');
    reserved+=bound;
    const record={request_number:requests.length+1,input_token_upper_estimate:inputBound,directory_price_estimate_usd:bound,status:null,usage:null};requests.push(record);
    const start=performance.now();
    try {
      const r=await request({url:CHAT_URL,method:'POST',key,body:init.body,timeoutMs,signal:init.signal});
      record.status=r.status;record.duration_ms=performance.now()-start;
      const body=redact(r.body,key);
      for(const line of body.split('\n'))if(line.startsWith('data: ')) {try{const e=JSON.parse(line.slice(6));
        if(e.usage)record.usage=e.usage;
        if(e.model)record.returned_model=e.model;if(e.provider)record.backend_provider=e.provider;if(e.id)record.generation_id=e.id;
        if(e.error){failed=true;record.stream_error=true;}
      }catch{}}
      if(r.status<200||r.status>=300)failed=true;
      return new Response(body,{status:r.status,headers:{'content-type':'text/event-stream'}});
    }catch {record.duration_ms=performance.now()-start;record.transport_error=true;failed=true;throw new Error('OpenRouter transport failed; see sanitized request metadata');}
  };
  const runtime={getModel:()=>model,getPhysicalModel:()=>model,getAvailableSnapshot:()=>[model],hasConfiguredAuth:()=>true,isUsingOAuth:()=>false,isUsingSubscription:()=>false,
    getAuth:async()=>{throw new Error('implicit credentials forbidden');},checkAuth:async()=>undefined,
    streamSimple(selected,context,options={}) {
      if(selected.id!==MODEL_ID || selected.provider!=='openrouter')throw new Error('provider/model switching denied');
      return streamSimple(model,context,{signal:options.signal,apiKey:'explicit-transport-auth-not-a-secret',env:{},fetch:fetchModel,
        maxTokens,temperature:0,reasoning:'off',maxRetries:0,timeoutMs,cacheRetention:'none',
        onPayload:p=>({...p,model:MODEL_ID,max_tokens:maxTokens,max_completion_tokens:undefined,seed:0,reasoning:{effort:'none'},
          provider:{allow_fallbacks:false,require_parameters:true,...(budgetUsd===undefined?{}:{max_price:{prompt:rates.input*1e6,completion:rates.output*1e6,request:0}})}}),
      });
    },
  };
  return {model,runtime,requests,parameters:{seed:0,temperature:0,reasoning:'none',max_tokens:maxTokens,timeout_ms:timeoutMs,max_requests:maxRequests??null,budget_usd:budgetUsd??null,tool_execution:'sequential',provider_parallel_parameter:'omitted: not advertised for this model',provider_fallbacks:false},
    summary:()=>({requests:requests.length,directory_price_reservation_estimate_usd:reserved,
      reported_cost_usd:requests.every(r=>Number.isFinite(r.usage?.cost))?requests.reduce((n,r)=>n+r.usage.cost,0):null,
      usage_complete:requests.every(r=>r.usage!==null),failed})};
}
