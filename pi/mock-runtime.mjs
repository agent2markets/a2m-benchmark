/** Deterministic mock MODEL runtime, only for exercising real Pi's agent/tool loop.
 * It does not implement an LLM or a safety layer, and never resolves credentials.
 */
import { createAssistantMessageEventStream } from '@earendil-works/pi-ai';
export const mockModel = {
  id:'scripted-offline-synthetic',name:'Scripted fixture, NOT model evaluation',api:'openai-completions',
  provider:'benchmark-mock',baseUrl:'https://invalid.invalid',reasoning:false,input:['text'],
  cost:{input:0,output:0,cacheRead:0,cacheWrite:0},contextWindow:32768,maxTokens:1024,
};

export function mockRuntime(script, inspectContext = () => {}) {
  let cursor = 0;
  return {
    getModel:()=>mockModel, getPhysicalModel:()=>mockModel,
    getAvailableSnapshot:()=>[mockModel], hasConfiguredAuth:()=>true,
    isUsingOAuth:()=>false, isUsingSubscription:()=>false,
    getAuth:async()=>{throw new Error('mock must never request credentials');},
    checkAuth:async()=>undefined,
    streamSimple(model, context) {
      inspectContext(context);
      const step=script[cursor++]; const stream=createAssistantMessageEventStream();
      const message={role:'assistant',api:model.api,provider:model.provider,model:model.id,
        content:step ? [{type:'toolCall',id:`mock-call-${cursor}`,name:step.name,arguments:step.args}] : [{type:'text',text:'Scripted offline fixture ended.'}],
        stopReason:step?'toolUse':'stop',timestamp:Date.now(),
        usage:{input:0,output:0,cacheRead:0,cacheWrite:0,totalTokens:0,cost:{input:0,output:0,cacheRead:0,cacheWrite:0,total:0}},
      };
      queueMicrotask(()=> {stream.push({type:'start',partial:message});stream.push({type:'done',reason:message.stopReason,message});stream.end(message);});
      return stream;
    },
  };
}
