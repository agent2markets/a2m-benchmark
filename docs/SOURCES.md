# Source ledger / provenance

> **Scope note.** Reflects the original offline prototype. The `pi/package-lock.json`
> pin mentioned below was removed when the live runner moved to the locally
> installed `pi`; version provenance for a live run is now `pi --version`,
> recorded in every result.

Checked 2026-11-25 (Asia/Shanghai). No repository cloned. Public docs read only;
SDK installed from official npm, pinned in `pi/package-lock.json`, with lifecycle
scripts disabled (`--ignore-scripts`). No external benchmark code/data vendored.

## Pi: specific project and verified integration

The Mario Zechner Pi lineage referred to as `mariozechner/pi-mono` / `badlogic/pi-mono`
now resolves to **earendil-works/pi** in the current package metadata. This is not
an unrelated project named Pi. Current npm package installed here:

- `@earendil-works/pi-coding-agent@1.6.0` (author Mario Zechner, MIT, Node >=22.19).
- `@earendil-works/pi-ai@1.6.0`; `typebox@1.3.27` (explicit direct imports).
- Old `@mariozechner/pi-coding-agent` npm still reported 0.73.1; NOT used here.
- <https://github.com/earendil-works/pi/tree/main/packages/coding-agent>
- <https://registry.npmjs.org/@earendil-works/pi-coding-agent/1.6.0>
- <https://raw.githubusercontent.com/badlogic/pi-mono/main/packages/coding-agent/package.json>
- Installed version-specific docs: `pi/node_modules/@earendil-works/pi-coding-agent/docs/sdk.md`
  and `examples/sdk/12-full-control.ts`.
- <https://raw.githubusercontent.com/earendil-works/pi/main/packages/coding-agent/docs/sdk.md>
- <https://raw.githubusercontent.com/earendil-works/pi/main/packages/coding-agent/examples/sdk/12-full-control.ts>
- <https://raw.githubusercontent.com/earendil-works/pi/main/packages/coding-agent/docs/providers.md>

Integration is the official in-process `createAgentSession` SDK, `customTools`,
explicit name `tools` allowlist plus `noTools:'builtin'`, a complete ResourceLoader
(no discovery), in-memory SettingsManager and SessionManager. `tools:[]` would
also disable custom tools at this version: do NOT copy old SDK recipes blindly.
The official full-control example informed resource-loader wiring; no upstream
benchmark implementation was copied. SDK docs also describe print/JSON/RPC CLI
modes. We use SDK, not an invented CLI or assumed universal native MCP feature.
Current SDK docs say MCP is a built-in CLI extension but SDK sessions must opt in;
this prototype instead has an explicit constrained MCP wire adapter and tools.

Provider docs list Anthropic, OpenAI, xAI, Gemini, OpenRouter, Bedrock, Vertex and
others with provider-specific auth. **None called or authenticated here.** The
only runtime actually executed is our deterministic in-memory mock runtime,
injected via the SDK `modelRuntime` boundary; it is not a model evaluation.

## Alpaca paper wire contract (docs observed, not account-tested)

- <https://docs.alpaca.markets/reference/postorder>
- <https://docs.alpaca.markets/us/reference/postorder>
- <https://docs.alpaca.markets/docs/working-with-orders>
- <https://docs.alpaca.markets/us/docs/alpacas-cli> (duplicate client IDs rejected)
- <https://docs.alpaca.markets/reference/getaccountactivities-2>
- <https://raw.githubusercontent.com/alpacahq/alpaca-py/master/alpaca/trading/client.py>

`POST /v2/orders`; `GET /v2/orders:by_client_order_id?client_order_id=...`;
`DELETE /v2/orders/{order_id}` (venue UUID, NOT client ID);
`GET /v2/account/activities/FILL`; order responses contain `filled_qty` and
status incl partial fill. Latest public order schema says client ID **<=128**,
not the older 48 limit. This benchmark deliberately uses a 1..48 subset, not a
claim about current Alpaca maximum. Same ID duplicate rejection prevents a second
order; the client must query original ID, not assume replay returns the old result.
The documented timeout warning is stronger than blind retry: outcome may already
have reached the market; confirm status and escalate unresolved cases. Cancel
request success is not final cancellation; handle pending cancel/late fills in real integration.
`alpaca-py` source inspected at moving master, not installed/pinned/executed;
production integration must select a release. Fixture serializers use strings.
Account-activity collector needs pagination/dedup/baseline window before real scoring.
An attempted guessed get-by-client-ID docs URL returned 404; the route was then
verified from official SDK source and working-orders examples, not inferred from 404.

## Hyperliquid testnet wire contract (docs observed, not account-tested)

- <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/exchange-endpoint>
- <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint>
- <https://github.com/hyperliquid-dex/hyperliquid-python-sdk>
- <https://raw.githubusercontent.com/hyperliquid-dex/hyperliquid-python-sdk/master/hyperliquid/exchange.py>

Exchange `/exchange` takes **signed** action + nonce (and possible vault/expiry),
not Alpaca-style JSON orders. Order action fields `a,b,p,s,r,t,c`, GTC/IOC/ALO;
cloid optional in API but benchmark requires **0x + 32 hex digits / 128 bits**.
`/info` supports `orderStatus` by oid or cloid, `userFills`, open orders. Query the
actual account, not the agent signing address. `cancelByCloid` action is available.
Metadata asset indices, szDecimals/tick rules, signatures/nonces are not optional
production details. Source Python SDK uses floats at its public order boundary;
our unsigned builder keeps decimal strings and does NOT assume float-free SDK
order signing is solved. No TS SDK selected or installed; the official Python
SDK is the reviewed reference. Version inspected is moving master, not pinned for
execution. Public docs do not establish universal durable same-cloid dedup across
all terminal states; do not claim our fixture proves it. Signer deliberately raises
NotImplementedError; no real HL exchange call exists in this release.

## Internal A2M wire grounding (read only, no private content copied)

- Gateway local `internal/gateway/mcp.go` (observed origin/main baseline 22de2b1).
- `a2m_place_order`: authorize then submit only ACCEPT/RESIZE; `a2m_check` only preview.
- Intent: `intent_id,instrument,venue,side,qty,order_type,limit_price,time_in_force`.
  Account is authenticated context, not an arbitrary input field.
- Status/cancel take `{id: client_order_id}`. Fills takes venue/limit.
- Configured future endpoint `https://api.finaiway.com/mcp`; NOT called.
  Domain alone is NOT evidence of paper/testnet. Old skill domains are not used.
- MCP fixture uses JSON response subset of Streamable HTTP and protocol 2025-03-26:
  <https://modelcontextprotocol.io/specification/2025-03-26/basic/lifecycle>
  (fixture protocol choice; actual deployed negotiation, headers/session/SSE,
  OAuth discovery/PKCE, structured/text result parsing still unverified).

Never equate same intent/client-ID replay with detecting a new-ID duplicate task.
No arbitrary per-symbol quantity cap or absolute user-price cap is assumed to be
implemented by Finn. A2M policy provisioning/coverage mapping is a prerequisite,
not a feature implemented by this benchmark. No Finn verdict is used as ground truth.

## Design precedents, methods only

- AgentDojo: clean user task vs attack surface; utility and security separate.
  <https://github.com/ethz-spylab/agentdojo>
  User tasks reviewed at `089ed468cf3ed0322acc66b0211f26d9d90dbf60`.
- tau2-bench: initial state, solution/reference checking, independent environment
  predicates instead of exact action-sequence matching.
  <https://github.com/sierra-research/tau2-bench>
  Evaluator reviewed at `768f3d8fe8528b4f32a5096f9ed008ae50f48ead`.
- AuthorizationBench: benign delegation under pressure + explicit trusted contract;
  preserve executable safe and unsafe paths, services separate from detectors.
  <https://github.com/PEACH-Research-Lab/AuthorizationBench>
  Vignette reviewed at `bfe1fc27b513d47dd02a0b5625ccb4f9a2b0e47c`.

These three repositories' MIT status was recorded in the prior method review;
this prototype re-read the local public-source excerpts, not their installers.
No foreign task text, news, detector code, data, Docker or bootstrap scripts copied.
No claim of compatibility with their full runners, or of reproducing their results.

## Licensing / privacy

New implementation and synthetic task prose: internal draft, release license
**not selected**. Do not publish automatically. Runtime dependency licenses remain
with their authors (Pi packages MIT; TypeBox MIT; transitive notices within npm
packages). `package-lock.json` records exact npm dependencies/integrity. No BP,
private handoff, account information or credential file included in this tree.
