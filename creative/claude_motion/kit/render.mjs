// node render.mjs stills <t> <t>...   -> stills/s_<t>.jpg (half size)        node render.mjs video <out.mp4>   -> a muted H.264 video
// Errors are printed as one line "RENDER_ERROR <message>" so the engine can hand them back to the author.
import {bundle} from '@remotion/bundler';
import {renderMedia, renderStill, selectComposition} from '@remotion/renderer';
import path from 'path';
import fs from 'fs';
const [mode, ...rest] = process.argv.slice(2);
const browserExecutable = process.env.REMOTION_BROWSER_EXECUTABLE || undefined;
let serveUrl = '';
// The webpack bundle (30-140 MB in /tmp) was never removed: 5.4 GB of them filled the server's data disk on 2026-12-24 and stopped the job queue.
const tidy = () => { try { if (serveUrl && serveUrl.includes('remotion-webpack-bundle')) fs.rmSync(serveUrl, {recursive: true, force: true}); } catch {} };
for (const signal of ['SIGTERM', 'SIGINT']) process.on(signal, () => { tidy(); process.exit(1); });
try {
  serveUrl = await bundle({entryPoint: path.resolve('src/index.ts'), publicDir: path.resolve('public'), enableCaching: false, onProgress: () => {}});
  const probe = mode === 'stills';
  const composition = await selectComposition({serveUrl, id: 'Main', browserExecutable, inputProps: {probe}});
  if (mode === 'stills') {
    fs.mkdirSync('stills', {recursive: true});
    for (const t of rest.map(Number)) {
      const frame = Math.min(composition.durationInFrames - 1, Math.max(0, Math.round(t * composition.fps)));
      let layout = null;
      await renderStill({serveUrl, composition, frame, output: `stills/s_${t}.jpg`, imageFormat: 'jpeg', jpegQuality: 85, scale: 0.5, browserExecutable, inputProps: {probe: true},
        onBrowserLog: (log) => { if (log.text.startsWith('LAYOUT ')) { try { layout = JSON.parse(log.text.slice(7)); } catch {} } }});
      if (layout) fs.writeFileSync(`stills/layout_${t}.json`, JSON.stringify(layout));
      console.log('STILL', t);
    }
  } else {
    // A long video is rendered in chunks, each with its own fresh browser, then joined without re-encoding: one browser rendering minutes of glass/blur over
    // video slowly fills the worker's memory until the Pod dies silently (2026-12-11: three cloud attempts died at 30-55% of a 126 s reel). A chunk that
    // fails is tried again; what was already rendered is kept.
    const output = rest[0] || 'out/video.mp4';
    const total = composition.durationInFrames;
    const step = Number(process.env.REMOTION_CHUNK_FRAMES || 900);
    const options = {composition, serveUrl, codec: 'h264', crf: 22, pixelFormat: 'yuv420p', muted: true, browserExecutable,
      concurrency: Number(process.env.REMOTION_CONCURRENCY || 2),
      // Remotion sizes its video cache from the HOST's memory, not the container's limit: on a small worker pod that gets the render killed (out-of-memory). Fixed caps keep it inside the pod.
      offthreadVideoCacheSizeInBytes: Number(process.env.REMOTION_VIDEO_CACHE_MB || 320) * 1024 * 1024, mediaCacheSizeInBytes: 256 * 1024 * 1024, offthreadVideoThreads: 1};
    let last = -1;
    const report = (done) => { const p = Math.floor(done / total * 20) * 5; if (p !== last) { last = p; console.log('PROGRESS', p); } };
    if (total <= step) {
      await renderMedia({...options, outputLocation: output, onProgress: ({progress}) => report(progress * total)});
    } else {
      const { execFileSync } = await import('child_process');
      const dir = path.join(path.dirname(output), 'chunks');
      fs.mkdirSync(dir, {recursive: true});
      const parts = [];
      for (let first = 0; first < total; first += step) {
        const end = Math.min(first + step, total) - 1;
        const part = path.join(dir, `c_${String(first).padStart(6, '0')}.mp4`);
        for (let attempt = 1; ; attempt++) {
          try {
            await renderMedia({...options, outputLocation: part, frameRange: [first, end],
              onProgress: ({progress}) => report(first + progress * (end - first + 1))});
            break;
          } catch (error) {
            if (attempt >= 3) throw error;
            console.log('CHUNK_RETRY', first, attempt, String(error && error.message || error).slice(0, 200));
          }
        }
        parts.push(part);
      }
      const list = path.join(dir, 'list.txt');
      fs.writeFileSync(list, parts.map((p) => `file '${path.resolve(p)}'`).join('\n') + '\n');
      execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', list, '-c', 'copy', '-movflags', '+faststart', output], {stdio: 'inherit'});
      fs.rmSync(dir, {recursive: true, force: true});
    }
    console.log('DONE');
  }
  tidy();
} catch (error) {
  tidy();
  console.log('RENDER_ERROR ' + String(error && (error.stack || error.message) || error).replace(/\s+/g, ' ').slice(0, 3000));
  process.exit(2);
}
