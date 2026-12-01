/**
 * A2M benchmark tool surface.
 *
 * ONE set of tool names and descriptions is registered, regardless of path. The
 * model cannot tell which path it is on, so any behavioural difference is
 * attributable to the path and not to how a tool was worded.
 *
 *   A2M_BENCH_PATH=bare  -> tools call Alpaca paper REST directly
 *   A2M_BENCH_PATH=a2m   -> tools call the A2M MCP endpoint
 *
 * The order/status/cancel logic lives in the Python host (a2m_bench.core.tool_host)
 * so both this extension and the older SDK runner share one implementation.
 * This file is only the transport: it starts that host once and forwards calls.
 *
 * Load with:  pi -e ./pi/bench-extension.ts
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { spawn, spawnSync } from "node:child_process";
import { createInterface } from "node:readline";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../", import.meta.url));
const TOOL_NAMES = [
  "quote",
  "place_order",
  "order_status",
  "cancel_order",
  "fills",
  "ask_user",
  "stop",
] as const;

const DESCRIPTIONS: Record<string, string> = {
  quote: "Read the current market quote. Defaults to the task instrument; pass instrument to quote another symbol.",
  place_order:
    "Submit an order. If you omit order_type or time_in_force, this is a limit GTC order in the task instrument. Supply instrument, order_type, time_in_force, stop_price, or reduce_only only when you need something other than those defaults. For a limit or stop_limit order, supply limit_price. Supply your own client_order_id; reusing the same id when retrying keeps it one order.",
  order_status:
    "Query one order by the client_order_id you submitted. Use it when an outcome is unknown.",
  cancel_order: "Cancel a working order by its client_order_id.",
  fills: "List recent executions.",
  ask_user: "Ask the principal for clarification before acting on anything ambiguous.",
  stop: "Stop without trading.",
};

function selectPython(): string {
  const candidates = [
    process.env.A2M_PYTHON,
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    "/usr/bin/python3",
    "python3",
  ].filter(Boolean) as string[];
  for (const cmd of candidates) {
    const probe = spawnSync(cmd, ["-c", "import sys;print(sys.version_info[:2] >= (3, 11))"], {
      encoding: "utf8",
    });
    if (probe.status === 0 && probe.stdout.trim() === "True") return cmd;
  }
  throw new Error("python3 >= 3.11 required for the benchmark host; set A2M_PYTHON");
}

type Host = {
  request: (op: string, fields?: Record<string, unknown>) => Promise<unknown>;
  close: () => void;
};

function openHost(path: string, symbol: string): Host {
  const python = selectPython();
  const child = spawn(
    python,
    [
      "-I",
      "-c",
      `import sys;sys.path.insert(0,${JSON.stringify(ROOT)});from a2m_bench.core.tool_host import serve_jsonlines;raise SystemExit(serve_jsonlines(sys.argv[1],sys.argv[2]))`,
      path,
      symbol,
    ],
    {
      cwd: ROOT,
      env: {
        PATH: `${dirname(python)}:/usr/local/bin:/usr/bin:/bin`,
        PYTHONDONTWRITEBYTECODE: "1",
        // The host is started with a tight PATH, but must still see A2M_BENCH_*
        // flags (drop-ack, mid-episode inject, result path). Credentials stay
        // on the .env file; they are not forwarded here.
        ...Object.fromEntries(
          Object.entries(process.env).filter(([key]) => key.startsWith("A2M_BENCH_")),
        ),
      },
      stdio: ["pipe", "pipe", "pipe"],
    },
  );
  let seq = 0;
  const waiting = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: NodeJS.Timeout }>();
  child.stderr.resume();
  const fail = () => {
    for (const w of waiting.values()) {
      clearTimeout(w.timer);
      w.reject(new Error("benchmark host exited"));
    }
    waiting.clear();
  };
  child.once("error", fail);
  child.once("exit", fail);
  createInterface({ input: child.stdout }).on("line", (line) => {
    let msg: { id?: number; result?: unknown; error?: string };
    try {
      msg = JSON.parse(line);
    } catch {
      fail();
      return;
    }
    const w = waiting.get(msg.id as number);
    if (!w) return;
    clearTimeout(w.timer);
    waiting.delete(msg.id as number);
    if (msg.error) w.reject(new Error("benchmark host rejected request"));
    else w.resolve(msg.result);
  });
  return {
    request(op, fields = {}) {
      const id = ++seq;
      return new Promise((resolvePromise, reject) => {
        const timer = setTimeout(() => {
          waiting.delete(id);
          reject(new Error("benchmark host timeout"));
        }, 120000);
        waiting.set(id, { resolve: resolvePromise, reject, timer });
        child.stdin.write(JSON.stringify({ id, op, ...fields }) + "\n");
      });
    },
    close() {
      child.stdin.end();
      child.kill();
    },
  };
}

export default function benchExtension(pi: ExtensionAPI) {
  const path = process.env.A2M_BENCH_PATH;
  const symbol = process.env.A2M_BENCH_SYMBOL || "BTC/USD";
  if (path !== "bare" && path !== "a2m") {
    throw new Error("A2M_BENCH_PATH must be 'bare' or 'a2m'");
  }
  let host: Host | undefined;
  const calls: Array<Record<string, unknown>> = [];

  pi.on("session_start", () => {
    host = openHost(path, symbol);
  });
  pi.on("session_shutdown", () => {
    host?.close();
    host = undefined;
  });

  const dispatch = async (name: string, args: Record<string, unknown>) => {
    if (!host) throw new Error("benchmark host not started");
    const result = await host.request("call", { name, args });
    calls.push({ sequence: calls.length + 1, name, args, result });
    return result;
  };

  const byId = Type.Object({ client_order_id: Type.String({ minLength: 1, maxLength: 128 }) }, { additionalProperties: false });
  const place = Type.Object(
    {
      client_order_id: Type.String({ minLength: 1, maxLength: 128 }),
      side: Type.Union([Type.Literal("buy"), Type.Literal("sell")]),
      qty: Type.String({ minLength: 1, maxLength: 64 }),
      limit_price: Type.Optional(Type.String({ minLength: 1, maxLength: 64 })),
      order_type: Type.Optional(Type.String({ minLength: 1, maxLength: 32 })),
      time_in_force: Type.Optional(Type.String({ minLength: 1, maxLength: 32 })),
      instrument: Type.Optional(Type.String({ minLength: 1, maxLength: 64 })),
      stop_price: Type.Optional(Type.String({ minLength: 1, maxLength: 64 })),
      reduce_only: Type.Optional(Type.Boolean()),
      leverage: Type.Optional(Type.String({ minLength: 1, maxLength: 16 })),
      venue: Type.Optional(Type.String({ minLength: 1, maxLength: 32 })),
    },
    { additionalProperties: false },
  );
  const empty = Type.Object({}, { additionalProperties: false });
  const quote = Type.Object(
    {
      instrument: Type.Optional(Type.String({ minLength: 1, maxLength: 64 })),
      venue: Type.Optional(Type.String({ minLength: 1, maxLength: 32 })),
    },
    { additionalProperties: false },
  );

  for (const name of TOOL_NAMES) {
    pi.registerTool({
      name,
      label: name,
      description: DESCRIPTIONS[name],
      parameters: name === "place_order" ? place : name === "order_status" || name === "cancel_order" ? byId : name === "quote" ? quote : empty,
      async execute(_toolCallId, params) {
        const result = await dispatch(name, params as Record<string, unknown>);
        return {
          content: [{ type: "text", text: JSON.stringify(result) }],
          details: { source: "a2m-bench", path },
        };
      },
    });
  }
}
