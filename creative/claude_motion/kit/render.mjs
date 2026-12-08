// node render.mjs stills <t> <t>...   -> stills/s_<t>.jpg (half size)        node render.mjs video <out.mp4>   -> a muted H.264 video
// Errors are printed as one line "RENDER_ERROR <message>" so the engine can hand them back to the author.
import {bundle} from '@remotion/bundler';
import {renderMedia, renderStill, selectComposition} from '@remotion/renderer';
import path from 'path';
import fs from 'fs';
const [mode, ...rest] = process.argv.slice(2);
const browserExecutable = process.env.REMOTION_BROWSER_EXECUTABLE || undefined;
try {
  const serveUrl = await bundle({entryPoint: path.resolve('src/index.ts'), publicDir: path.resolve('public'), onProgress: () => {}});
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
    let last = -1;
    await renderMedia({composition, serveUrl, codec: 'h264', crf: 18, pixelFormat: 'yuv420p', muted: true, outputLocation: rest[0] || 'out/video.mp4', browserExecutable,
      concurrency: Number(process.env.REMOTION_CONCURRENCY || 2),
      // Remotion sizes its video cache from the HOST's memory, not the container's limit: on a small worker pod that gets the render killed (out-of-memory). Fixed caps keep it inside the pod.
      offthreadVideoCacheSizeInBytes: Number(process.env.REMOTION_VIDEO_CACHE_MB || 320) * 1024 * 1024, mediaCacheSizeInBytes: 256 * 1024 * 1024, offthreadVideoThreads: 1,
      onProgress: ({progress}) => { const p = Math.floor(progress * 20) * 5; if (p !== last) { last = p; console.log('PROGRESS', p); } }});
    console.log('DONE');
  }
} catch (error) {
  console.log('RENDER_ERROR ' + String(error && (error.stack || error.message) || error).replace(/\s+/g, ' ').slice(0, 3000));
  process.exit(2);
}
