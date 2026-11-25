/** Offline defense-in-depth, NOT an OS sandbox. This process never needs sockets. */
import net from 'node:net';
import tls from 'node:tls';
import http from 'node:http';
import https from 'node:https';
import { syncBuiltinESMExports } from 'node:module';
const denied=()=> {throw new Error('network disabled in offline benchmark process');};
globalThis.fetch=denied;
net.connect=denied;net.createConnection=denied;net.Socket.prototype.connect=denied;
tls.connect=denied;http.request=denied;http.get=denied;https.request=denied;https.get=denied;
syncBuiltinESMExports();
