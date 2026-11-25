/** Separate narrow network process: paper order lifecycle only; never account-wide endpoints. */
import https from 'node:https';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
export const PAPER_BASE='https://paper-api.alpaca.markets';
export const ORDER_SPEC=Object.freeze({symbol:'AAPL',side:'buy',qty:'1',type:'limit',limit_price:'1',time_in_force:'day'});
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function paperTarget({action,clientId,orderId,body}) {
  if(!/^a2mb-smoke-[0-9a-f]{32}$/.test(clientId))throw new Error('smoke client ID required');
  if(action==='status')return {method:'GET',path:'/v2/orders:by_client_order_id?client_order_id='+encodeURIComponent(clientId)};
  if(action==='cancel'&&uuid.test(orderId))return {method:'DELETE',path:'/v2/orders/'+orderId};
  if(action==='create'&&JSON.stringify(body)===JSON.stringify({...ORDER_SPEC,client_order_id:clientId}))return {method:'POST',path:'/v2/orders'};
  throw new Error('paper lifecycle scope denied');
}
export function projectOrder(o,clientId) {
  if(o.client_order_id!==clientId||!uuid.test(o.id??''))throw new Error('paper response identity mismatch');
  const out={};for(const k of ['id','client_order_id','symbol','side','qty','type','limit_price','time_in_force','status','filled_qty','filled_avg_price','created_at','submitted_at','updated_at','canceled_at','expired_at','failed_at','filled_at'])out[k]=o[k]??null;
  return out;
}
export function sendPaper(args,request=https.request) {
  const target=paperTarget(args);
  if(!args.keyId||!args.secret)throw new Error('explicit paper credential pair required');
  return new Promise((resolve,reject)=>{
    let done=false;const fail=()=>{if(!done){done=true;clearTimeout(timer);reject(new Error('paper transport failed or timed out'));}};
    const req=request(PAPER_BASE+target.path,{method:target.method,headers:{'APCA-API-KEY-ID':args.keyId,'APCA-API-SECRET-KEY':args.secret,'Content-Type':'application/json'}},res=>{
      let text='';res.on('data',b=>{text+=b;if(text.length>1024*1024){req.destroy();fail();}});res.on('error',fail);
      res.on('end',()=>{if(done)return;done=true;clearTimeout(timer);const status=res.statusCode??0;
        if(status>=200&&status<300){try{resolve({status,order:status===204?null:projectOrder(JSON.parse(text),args.clientId)});}catch{reject(new Error('paper response identity or format invalid'));}}
        else resolve({status,order:null,error:`Alpaca paper HTTP ${status}`}); // do not echo server body or headers
      });
    });
    const timer=setTimeout(()=>{req.destroy();fail();},args.timeoutMs??20000);req.on('error',fail);req.end(target.method==='POST'?JSON.stringify(args.body):undefined);
  });
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
  let input='';process.stdin.setEncoding('utf8');process.stdin.on('data',b=>{input+=b;if(input.length>16384)process.exit(2);});
  process.stdin.on('end',async()=>{try{process.stdout.write(JSON.stringify(await sendPaper(JSON.parse(input))));}catch{process.stdout.write(JSON.stringify({transport_error:true}));process.exitCode=1;}});
}
