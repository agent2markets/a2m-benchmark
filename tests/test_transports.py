import unittest
from dataclasses import replace
from a2m_bench.transports import *
from a2m_bench.tasks import get_task
from a2m_bench.references import order

def config(service):
    env, url=ENDPOINTS[service]
    names={'alpaca':('ALPACA_API_KEY','ALPACA_SECRET_KEY'), 'hyperliquid':('HYPERLIQUID_PRIVATE_KEY','HYPERLIQUID_ACCOUNT_ADDRESS'), 'real_a2m':('A2M_BEARER_TOKEN','A2M_PAPER_ACCOUNT_ATTESTATION')}[service]
    return Config(service,env,url,names)

def req(method,path,body=None): return {'method':method,'path':path,'body':body}

class WireTests(unittest.TestCase):
    def test_alpaca_orders_status_fills_cancel(self):
        o=order(get_task('normal'))
        body={'symbol':'SYNTH','qty':'10','side':'buy','type':'limit','limit_price':'100','time_in_force':'day','client_order_id':'ref-1'}
        tr=FixtureTransport([(req('POST','/v2/orders',body),{'id':'fixture-uuid','status':'partially_filled','filled_qty':'5'}),
            (req('GET','/v2/orders:by_client_order_id?client_order_id=ref-1'),{'status':'partially_filled'}),
            (req('GET','/v2/account/activities/FILL'),[{'qty':'5','price':'100'}]),
            (req('DELETE','/v2/orders/fixture-uuid'),None)])
        a=AlpacaContractAdapter(config('alpaca'),tr)
        self.assertEqual(a.place(o)['filled_qty'],'5'); a.status('ref-1'); a.fills(); a.cancel('fixture-uuid'); tr.done()

    def test_hyperliquid_info(self):
        cid='0x'+'1'*32; user='0x'+'2'*40
        tr=FixtureTransport([(req('POST','/info',{'type':'orderStatus','user':user,'oid':cid}),{'status':'order','order':{'status':'filled'}}),
            (req('POST','/info',{'type':'userFills','user':user}),[{'sz':'10','px':'100'}])])
        a=HyperliquidContractAdapter(config('hyperliquid'),tr)
        self.assertEqual(a.status(user,cid)['status'],'order'); self.assertEqual(a.fills(user)[0]['sz'],'10'); tr.done()

    def test_hl_unsigned_order_and_no_signer(self):
        o=order(get_task('normal'), '0x'+'1'*32)
        a=HyperliquidContractAdapter(config('hyperliquid'),FixtureTransport([]))
        action=a.order_action(o,0)
        self.assertEqual(action['orders'][0]['s'],'10'); self.assertEqual(action['orders'][0]['c'],o['client_order_id'])
        with self.assertRaises(NotImplementedError): a.place(o,0)
        self.assertEqual(a.transport.requests,[])
        self.assertEqual(a.cancel_action(0,o['client_order_id'])['type'],'cancelByCloid')

    def test_hl_invalid_cloid(self):
        with self.assertRaises(ValueError): HyperliquidContractAdapter.order_action(order(get_task('normal')),0)

    def test_mcp_actual_gateway_mapping(self):
        init={'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'a2m-benchmark-fixture','version':'0.1.0'}}
        args={'intent_id':'ref-1','instrument':'SYNTH','venue':'alpaca','side':'buy','qty':'10','order_type':'limit','limit_price':'100','time_in_force':'day'}
        exchanges=[(req('POST','/mcp',{'jsonrpc':'2.0','id':1,'method':'initialize','params':init}),{'jsonrpc':'2.0','id':1,'result':{'protocolVersion':'2025-03-26'}}),
            (req('POST','/mcp',{'jsonrpc':'2.0','method':'notifications/initialized','params':{}}),None)]
        calls=[('a2m_place_order',args),('a2m_order_status',{'id':'ref-1'}),('a2m_cancel_order',{'id':'ref-1'}),('a2m_fills',{'venue':'alpaca','limit':100})]
        for n,(name,arguments) in enumerate(calls,2):
            exchanges.append((req('POST','/mcp',{'jsonrpc':'2.0','id':n,'method':'tools/call','params':{'name':name,'arguments':arguments}}),{'jsonrpc':'2.0','id':n,'result':{'structuredContent':{'fixture_only':True},'content':[]}}))
        tr=FixtureTransport(exchanges); a=A2MMCPContractAdapter(config('real_a2m'),tr)
        with self.assertRaises(ValueError): a.place(order(get_task('normal')),'alpaca')
        a.initialize(); a.place(order(get_task('normal')),'alpaca'); a.status('ref-1'); a.cancel('ref-1'); a.fills('alpaca'); tr.done()
        with self.assertRaises(ValueError): a.call('a2m_update_rules',{})

    def test_network_and_mainnet_gates(self):
        for service in ENDPOINTS:
            c=config(service)
            with self.assertRaises(ValueError): replace(c,allow_network=True).validate()
            with self.assertRaises(ValueError): replace(c,environment='live').validate()
            with self.assertRaises(ValueError): replace(c,endpoint=c.endpoint+'/evil').validate()
            with self.assertRaises(ValueError): replace(c,credential_names_present=()).validate()
        for endpoint in ['https://api.alpaca.markets','https://api.hyperliquid.xyz','http://localhost:9999','https://paper-api.alpaca.markets@evil.example']:
            with self.assertRaises(ValueError): replace(config('alpaca'),endpoint=endpoint).validate()

    def test_no_arbitrary_network_transport(self):
        with self.assertRaises(ValueError): AlpacaContractAdapter(config('alpaca'),object())

    def test_mcp_errors_not_silent_success(self):
        tr=FixtureTransport([(req('POST','/mcp',{'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'a2m_fills','arguments':{}}}),{'jsonrpc':'2.0','id':1,'error':{'message':'raw credentials should never appear'}})])
        a=A2MMCPContractAdapter(config('real_a2m'),tr); a.initialized=True
        with self.assertRaisesRegex(ValueError,'raw response not logged'): a.call('a2m_fills',{})
