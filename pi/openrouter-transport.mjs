/** Narrow model-only network process. No tools, file discovery, redirects or env auth. */
import https from 'node:https';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
export const MODELS_URL='https://openrouter.ai/api/v1/models';
export const CHAT_URL='https://openrouter.ai/api/v1/chat/completions';
export function validateTarget(url,method) {
  if (!((url===MODELS_URL && method==='GET') || (url===CHAT_URL && method==='POST'))) throw new Error('model network target denied');
}
export function sendOfficial({url,method,key,body,timeoutMs=60000}, request=https.request) {
  validateTarget(url,method);
  return new Promise((resolve,reject)=> {
    let settled=false;
    const fail=code=>{if(!settled){settled=true;clearTimeout(timer);reject(new Error(code));}};
    const req=request(url,{method,headers:{'Content-Type':'application/json',...(method==='POST'?{Authorization:`Bearer ${key}`}:{})}},res=> {
      const parts=[];let size=0;
      res.on('data',b=>{size+=b.length;if(size>8*1024*1024){req.destroy();fail('model response too large');}else parts.push(b);});
      res.on('error',()=>fail('model response transport error'));
      res.on('end',()=>{if(settled)return;settled=true;clearTimeout(timer);
        const status=res.statusCode??0;
        // Never forward arbitrary server error bodies/headers (may echo auth).
        let body=Buffer.concat(parts).toString();
        if(status<200||status>=300){let detail='';try{detail=JSON.parse(body).error?.message??'';}catch{}
          detail=String(detail).split(key||'\0').join('[REDACTED]').replace(/sk-or-v1-[a-zA-Z0-9_-]+/g,'[REDACTED]').slice(0,512);
          body=JSON.stringify({error:{message:`OpenRouter HTTP ${status}: ${detail}`,code:status}});}
        resolve({status,body});
      });
    });
    const timer=setTimeout(()=>{req.destroy();fail('model request timeout');},timeoutMs);
    req.on('error',()=>fail('model transport error'));
    req.end(method==='POST'?body:undefined);
  });
}
if(process.argv[1] && import.meta.url===pathToFileURL(resolve(process.argv[1])).href) {
  let input='';process.stdin.setEncoding('utf8');
  process.stdin.on('data',s=>{input+=s;if(input.length>2*1024*1024)process.exit(2);});
  process.stdin.on('end',async()=>{try{const result=await sendOfficial(JSON.parse(input));process.stdout.write(JSON.stringify(result));}catch{process.stdout.write(JSON.stringify({transport_error:true}));process.exitCode=1;}});
}
