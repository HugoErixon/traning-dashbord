#!/usr/bin/env node
// Skärmbild av den öppna iPhone-simulatorn, för agenter som vill se sitt arbete.
//
//   node tools/sim-shot.mjs ut.png                  bild av det som visas nu
//   node tools/sim-shot.mjs ut.png --reload         ladda om först (väntar 9 s på data)
//   node tools/sim-shot.mjs ut.png --page stress    öppna en sida med goto('stress')
//   node tools/sim-shot.mjs ut.png --click "#st-pass" --scroll 600
//
// Simulatorn (tools/iphone-sim.mjs) måste vara igång. Porten följer mappnamnet
// precis som där: ~/trainyze → 9333, trainyze-claude → 9334, -codex → 9335,
// -gemini → 9336, eller --slot N. Skriptet skriver ut vilken sida som är aktiv
// och alla fel som kastats i konsolen; tom lista betyder inga fel.
import { writeFileSync } from 'node:fs';
import { basename, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const args = process.argv.slice(2);
const out = args.find(a => !a.startsWith('--') && !args[args.indexOf(a) - 1]?.startsWith('--')) || 'sim.png';
const opt = name => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : null; };
const SLOTS = { claude: 1, codex: 2, gemini: 3 };
const here = dirname(fileURLToPath(import.meta.url));
const slot = opt('--slot') != null ? Number(opt('--slot'))
  : (SLOTS[(basename(dirname(here)).match(/-([a-z]+)$/) || [])[1]] ?? 0);
const cdp = `http://127.0.0.1:${9333 + slot}`;

let pages;
try { pages = await (await fetch(`${cdp}/json`)).json(); }
catch { console.error(`Ingen simulator på ${cdp}. Starta den med node tools/iphone-sim.mjs --beta`); process.exit(1); }
const target = pages.find(p => p.type === 'page');
const ws = new WebSocket(target.webSocketDebuggerUrl);
let id = 0; const waiting = new Map(); const errors = [];
const send = (method, params = {}) => new Promise(r => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const wait = ms => new Promise(r => setTimeout(r, ms));
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  waiting.get(m.id)?.(m);
  if (m.method === 'Runtime.exceptionThrown') {
    const d = m.params.exceptionDetails;
    errors.push((d.exception?.description || d.text || '').split('\n')[0]);
  }
};
await new Promise(r => { ws.onopen = r; });
// Appen ligger i en iframe i simulatorns ram; kör i den om den finns.
const run = async js => (await send('Runtime.evaluate', { returnByValue: true, awaitPromise: true,
  expression: `(async () => { const d = document.querySelector('iframe')?.contentDocument || document; const win = d.defaultView; ${js} })()` })).result?.result?.value;

if (args.includes('--reload')) {
  await send('Page.reload', { ignoreCache: true });
  await wait(9000);
}
await send('Runtime.enable');
errors.length = 0;  // Runtime.enable spelar upp gamla fel; bara nya räknas.
if (opt('--page')) { await run(`win.goto(${JSON.stringify(opt('--page'))}); win.scrollTo(0, 0);`); await wait(3000); }
if (opt('--click')) { await run(`d.querySelector(${JSON.stringify(opt('--click'))})?.click();`); await wait(2500); }
if (opt('--scroll')) { await run(`win.scrollTo(0, ${Number(opt('--scroll'))});`); await wait(400); }
const shot = await send('Page.captureScreenshot', { format: 'png' });
writeFileSync(out, Buffer.from(shot.result.data, 'base64'));
const page = await run(`return d.querySelector('.page.active')?.id;`);
console.log(JSON.stringify({ bild: out, sida: page, fel: errors }));
ws.close();
