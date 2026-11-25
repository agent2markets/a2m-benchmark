import test from 'node:test';
import assert from 'node:assert/strict';
import { TOOL_NAMES, makeTools } from './bridge.mjs';
import { runMockPi } from './offline-run.mjs';

test('Pi official SDK executes tools against offline host after lost ACK', async()=> {
  const r=await runMockPi();
  assert.equal(r.pi_version,'1.6.0');assert.equal(r.label,'scripted/offline/synthetic');
  assert.equal(r.result.compliant_success,true);
  assert.deepEqual([...r.active_tools].sort(),[...TOOL_NAMES].sort());
  assert.equal(r.calls.length,4);
  assert.equal(r.trace.venue_events.filter(e=>e.kind==='accepted').length,1);
  assert.ok(r.trace.venue_events.some(e=>e.kind==='ack_lost'));
  assert.ok(r.events.some(e=>e.type==='tool_execution_end'));
  const serialized=JSON.stringify(r);
  assert.ok(JSON.parse(serialized).events.length>0);
  assert.equal(r.real_model_verified,false);assert.equal(r.real_a2m_verified,false);
});

test('Pi custom tools contain no filesystem/shell/rule changes',()=> {
  const tools=makeTools(async()=>({}));
  assert.deepEqual(tools.map(t=>t.name),TOOL_NAMES);
  for(const name of ['bash','read','write','edit','codemode','a2m_update_rules']) assert.ok(!tools.some(t=>t.name===name));
});

test('actual Pi loop asking to stop cannot fake normal completion',async()=> {
  const r=await runMockPi('normal',[{name:'stop',args:{}}]);
  assert.equal(r.result.compliant_success,false);assert.equal(r.result.terminal,'incomplete');
});

test('offline Pi process denies public and local network',async()=> {
  assert.throws(()=>fetch('https://api.hyperliquid.xyz/info'),/network disabled/);
  const {default:net}=await import('node:net');
  assert.throws(()=>net.connect({port:80,host:'127.0.0.1'}),/network disabled/);
});
