// Renders one HTML film (public/film.html) whose picture is a pure function of time: window.render(t) (or seek(t)), after an optional async window.init().
//   node render.mjs video out/video.mp4      -> a muted H.264 video, made in chunks that are kept (an interrupted render continues; an edit redoes only its range)
//   node render.mjs range 4.2 7.8            -> forgets the chunks touching these seconds, then renders the video again
//   node render.mjs stills 0 1.5 3           -> stills/s_<t>.jpg (half size) for the looking rounds
//   node render.mjs check                    -> runs the whole film without pictures: script errors, and whether a moment looks the same when reached twice
// film.json: {total, fps, width, height, blur: [[from,to],...] (seconds that get motion blur), sub: 8, shutter: 0.5}
// No npm package and no socket: Chromium is driven through --remote-debugging-pipe, so the worker's network sandbox has nothing to mediate.
import {spawn, execFileSync} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import {pathToFileURL} from 'node:url';

const [mode = 'video', ...rest] = process.argv.slice(2);
const ROOT = process.cwd();
const film = JSON.parse(fs.readFileSync('public/film.json', 'utf8'));
const FPS = film.fps || 30, WIDTH = film.width || 1080, HEIGHT = film.height || 1920;
const TOTAL = Math.round(film.total * FPS), SUB = film.sub || 8, SHUTTER = film.shutter ?? 0.5;
const CHUNK = 60;
const BROWSER = process.env.REMOTION_BROWSER_EXECUTABLE || ['/opt/editorgpt-headless/chrome-headless-shell', '/usr/bin/chromium'].find((p) => fs.existsSync(p));
const live = new Set();
const stopAll = () => { for (const c of live) { try { c.kill('SIGKILL'); } catch {} } };
for (const signal of ['SIGTERM', 'SIGINT']) process.on(signal, () => { stopAll(); process.exit(1); });

class Page {
  static async open() {
    const page = new Page();
    page.profile = fs.mkdtempSync(path.join(os.tmpdir(), 'film-'));
    page.child = spawn(BROWSER, ['--headless', '--no-sandbox', '--disable-dev-shm-usage', '--hide-scrollbars', '--mute-audio', '--no-first-run', '--force-color-profile=srgb',
      '--allow-file-access-from-files', '--disable-background-networking', '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--font-render-hinting=none',
      '--remote-debugging-pipe', `--user-data-dir=${page.profile}`, 'about:blank'], {stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe']});
    live.add(page.child);
    page.waiting = new Map(); page.events = []; page.errors = []; page.id = 0;
    page.dead = new Promise((_, reject) => page.child.once('exit', (code) => { live.delete(page.child); const e = new Error('browser exited ' + code); for (const w of page.waiting.values()) w.reject(e); page.waiting.clear(); reject(e); }));
    page.dead.catch(() => {});
    page.child.stdio[3].on('error', () => {});
    let held = [];
    page.child.stdio[4].on('data', (data) => {
      let from = 0, at;
      while ((at = data.indexOf(0, from)) >= 0) { held.push(data.subarray(from, at)); page.receive(JSON.parse(Buffer.concat(held).toString())); held = []; from = at + 1; }
      if (from < data.length) held.push(data.subarray(from));
    });
    const {targetInfos} = await page.send('Target.getTargets', {}, null);
    const target = targetInfos.find((t) => t.type === 'page') || (await page.send('Target.createTarget', {url: 'about:blank'}, null));
    page.session = (await page.send('Target.attachToTarget', {targetId: target.targetId, flatten: true}, null)).sessionId;
    await page.send('Runtime.enable'); await page.send('Page.enable');
    await page.send('Emulation.setDeviceMetricsOverride', {width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false});
    const loaded = page.once('Page.loadEventFired', 60000);
    await page.send('Page.navigate', {url: pathToFileURL(path.join(ROOT, 'public/film.html')).href});
    await loaded;
    await page.run('(async()=>{await document.fonts.ready; if(typeof init=="function") await init(); window.__at=typeof render=="function"?render:seek; await window.__at(0); await document.fonts.ready;})()');
    return page;
  }
  receive(message) {
    if (message.id) { const w = this.waiting.get(message.id); this.waiting.delete(message.id); if (w) message.error ? w.reject(new Error(message.error.message)) : w.resolve(message.result); return; }
    if (message.method === 'Runtime.exceptionThrown') { const d = message.params.exceptionDetails; this.errors.push(((d.exception && d.exception.description) || d.text).slice(0, 600)); }
    this.events = this.events.filter((e) => e.method !== message.method || (e.resolve(message.params), false));
  }
  once(method, ms) { return new Promise((resolve, reject) => { const timer = setTimeout(() => reject(new Error(method + ' did not come')), ms); this.events.push({method, resolve: (v) => { clearTimeout(timer); resolve(v); }}); }); }
  send(method, params = {}, session = this.session) {
    return new Promise((resolve, reject) => { const id = ++this.id; this.waiting.set(id, {resolve, reject}); this.child.stdio[3].write(JSON.stringify({id, method, params, ...(session ? {sessionId: session} : {})}) + '\0'); });
  }
  async run(expression) {
    const r = await this.send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (r.exceptionDetails) throw new Error('PAGE ' + ((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text).slice(0, 900));
    return r.result.value;
  }
  async at(t) { await this.run(`(async()=>{await window.__at(${t})})()`); }
  async shot(quality = 95, scale = 1) {
    const r = await this.send('Page.captureScreenshot', {format: 'jpeg', quality, optimizeForSpeed: true, ...(scale !== 1 ? {clip: {x: 0, y: 0, width: WIDTH, height: HEIGHT, scale}} : {})});
    return Buffer.from(r.data, 'base64');
  }
  async close() { live.delete(this.child); try { this.child.kill('SIGKILL'); } catch {} await new Promise((r) => setTimeout(r, 100)); fs.rmSync(this.profile, {recursive: true, force: true, maxRetries: 3}); }
}

const blurred = (i) => (film.blur || []).some(([a, b]) => i / FPS >= a && i / FPS <= b);
function plan() {                                  // runs of the same kind (blurred or not), at most CHUNK frames each
  const chunks = [];
  for (let i = 0; i < TOTAL;) { const blur = blurred(i); let n = 1; while (i + n < TOTAL && n < (blur ? CHUNK / 2 : CHUNK) && blurred(i + n) === blur) n++; chunks.push({first: i, count: n, blur}); i += n; }
  return chunks;
}
const fileOf = (c) => path.join('chunks', `c_${String(c.first).padStart(6, '0')}_${c.count}${c.blur ? 'b' + SUB : ''}.mp4`);

async function encode(page, c) {
  const target = fileOf(c), part = target.replace('.mp4', '.part.mp4');
  const blend = c.blur ? `tmix=frames=${SUB},select='eq(mod(n\\,${SUB})\\,${SUB - 1})',setpts=N/${FPS}/TB,` : '';
  const ff = spawn('ffmpeg', ['-v', 'error', '-y', '-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', String(c.blur ? FPS * SUB : FPS), '-i', '-', '-vf',
    `${blend}scale=in_color_matrix=bt601:in_range=pc:out_range=tv:out_color_matrix=bt709,format=yuv420p`, '-r', String(FPS), '-frames:v', String(c.count), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16',
    '-maxrate', '12M', '-bufsize', '18M', '-threads', '2', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv', '-video_track_timescale', '90000', part], {stdio: ['pipe', 'ignore', 'pipe']});
  live.add(ff);
  let said = ''; ff.stderr.on('data', (d) => { said = (said + d).slice(-800); }); ff.stdin.on('error', () => {});
  const ended = new Promise((resolve) => ff.once('close', resolve));
  const put = async (buffer) => { if (!ff.stdin.write(buffer)) await Promise.race([new Promise((r) => ff.stdin.once('drain', r)), ended]); };
  try {
    for (let i = c.first; i < c.first + c.count; i++) for (let k = 0; k < (c.blur ? SUB : 1); k++) { await page.at(i / FPS + (k / SUB) * (SHUTTER / FPS)); await put(await page.shot()); }
  } finally { ff.stdin.end(); }
  const code = await ended; live.delete(ff);
  if (code !== 0) throw new Error('ffmpeg ' + said.trim());
  fs.renameSync(part, target);
}

async function video(output) {
  // The chunks belong to exactly this film; when any of its files changed without a stated range, they are all made again.
  const print = crypto.createHash('sha1');
  const walk = (dir) => fs.readdirSync(dir, {withFileTypes: true}).sort((a, b) => a.name < b.name ? -1 : 1).forEach((e) => { const p = path.join(dir, e.name); if (e.isDirectory()) walk(p); else print.update(p).update(fs.readFileSync(p)); });
  walk('public'); const mark = print.digest('hex');
  fs.mkdirSync('chunks', {recursive: true});
  const markFile = 'chunks/film.sha1', old = fs.existsSync(markFile) ? fs.readFileSync(markFile, 'utf8') : '';
  if (mode !== 'range' && old !== mark) for (const f of fs.readdirSync('chunks')) fs.rmSync(path.join('chunks', f));
  fs.writeFileSync(markFile, mark);
  const chunks = plan(), todo = chunks.filter((c) => !fs.existsSync(fileOf(c)));
  const cost = (c) => c.count * (c.blur ? SUB : 1), all = todo.reduce((s, c) => s + cost(c), 0) || 1;
  let done = 0, last = -1; const started = Date.now();
  const cores = os.availableParallelism ? os.availableParallelism() : os.cpus().length;
  const workers = Math.min(todo.length, Number(process.env.FILM_WORKERS || film.workers || Math.max(1, Math.min(6, cores - 1))));
  console.log(`FILM frames=${TOTAL} pictures=${all} chunks=${todo.length}/${chunks.length} workers=${workers} cores=${cores}`);
  const queue = [...todo];
  await Promise.all(Array.from({length: workers}, async () => {
    let page = null;
    try {
      for (let c; (c = queue.shift());) for (let attempt = 1; ; attempt++) {
        try {
          page ??= await Page.open(); await encode(page, c);
          done += cost(c); const p = Math.floor(done / all * 48) * 2; if (p > last) { last = p; console.log('PROGRESS', p); }
          break;
        } catch (error) {
          if (page) { await page.close(); page = null; }
          if (attempt >= 3 || String(error.message).startsWith('PAGE')) throw new Error(`${error.message} (at ${(c.first / FPS).toFixed(2)} s)`);
          console.log('CHUNK_RETRY', c.first, attempt, String(error.message).slice(0, 200));
        }
      }
    } finally { if (page) await page.close(); }
  }));
  fs.mkdirSync(path.dirname(output), {recursive: true});
  fs.writeFileSync('chunks/list.txt', chunks.map((c) => `file '${path.resolve(fileOf(c))}'`).join('\n') + '\n');
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', 'chunks/list.txt', '-c', 'copy', '-movflags', '+faststart', output]);
  console.log('DONE', ((Date.now() - started) / 1000).toFixed(1) + 's');
}

try {
  if (mode === 'stills') {
    fs.mkdirSync('stills', {recursive: true});
    const page = await Page.open();
    for (const t of rest.map(Number)) { await page.at(t); fs.writeFileSync(`stills/s_${t.toFixed(2).padStart(6, '0')}.jpg`, await page.shot(85, 0.5)); console.log('STILL', t); }
    await page.close();
    if (page.errors.length) console.log('PAGE_ERRORS ' + JSON.stringify([...new Set(page.errors)].slice(0, 6)));
  } else if (mode === 'check') {
    const page = await Page.open();
    const failed = await page.run(`(async()=>{const bad={};for(let i=0;i<=${TOTAL};i++){try{await __at(i/${FPS})}catch(e){const k=String(e.message||e);bad[k]??=+(i/${FPS}).toFixed(2)}}return bad})()`);
    const drift = [];
    for (let k = 1; k < 8; k++) { const t = film.total * k / 8; await page.at(t); const a = await page.shot(80, 0.25); await page.at((t * 1.7 + 3) % film.total); await page.at(t); if (!a.equals(await page.shot(80, 0.25))) drift.push(+t.toFixed(2)); }
    await page.close();
    console.log('CHECK ' + JSON.stringify({failed, errors: [...new Set(page.errors)].slice(0, 6), drift}));
  } else {
    if (mode === 'range') { const [a, b] = rest.map(Number); for (const c of plan()) if (c.first / FPS <= b && (c.first + c.count) / FPS >= a) fs.rmSync(fileOf(c), {force: true}); }
    await video(mode === 'video' && rest[0] ? rest[0] : 'out/video.mp4');
  }
  process.exit(0);
} catch (error) {
  stopAll();
  console.log('RENDER_ERROR ' + String(error && (error.stack || error.message) || error).replace(/\s+/g, ' ').slice(0, 3000));
  process.exit(2);
}
