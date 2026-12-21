#!/usr/bin/env node
'use strict';

const {spawn} = require('node:child_process');
const {createProxyBridge} = require('/usr/local/lib/sandbox-proxy-bridge.cjs');

(async () => {
  const args = process.argv.slice(2);
  const target = args.find(value => /^https?:\/\//i.test(value));
  const local = target && ['localhost', '127.0.0.1', '::1'].includes(new URL(target).hostname);
  const bridge = local ? null : await createProxyBridge();
  if (bridge?.value && !args.some(value => value.startsWith('--proxy-server='))) {
    args.unshift(`--proxy-server=${bridge.value.server}`);
  }
  // Playwright opens the DevTools pipe on descriptors 3 and 4. Node's
  // stdio: 'inherit' only carries stdin/stdout/stderr across this wrapper.
  const stdio = args.includes('--remote-debugging-pipe') ? [0, 1, 2, 3, 4] : 'inherit';
  const child = spawn('/usr/bin/chromium', args, {stdio, env: process.env});
  for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) {
    process.on(signal, () => child.kill(signal));
  }
  const [code, signal] = await new Promise(resolve => child.once('exit', (...value) => resolve(value)));
  await bridge?.close();
  if (signal) process.kill(process.pid, signal);
  process.exitCode = code == null ? 1 : code;
})().catch(error => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
});
