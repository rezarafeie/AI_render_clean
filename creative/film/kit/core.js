// The film kit: time, words, light and sound names. It has no scene, no layout and no look of its own.
import * as THREE from './three.module.min.js';
const cl = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)), mix = (a, b, p) => a + (b - a) * p, P = (t, at, dur) => cl((t - at) / dur);
const out = (p) => (p >= 1 ? 1 : 1 - Math.pow(2, -10 * cl(p))), inn = (p) => cl(p) ** 3, io = (p) => ((p = cl(p)) < .5 ? 8 * p ** 4 : 1 - Math.pow(-2 * p + 2, 4) / 2);
const spring = (p) => (p <= 0 ? 0 : p >= 1 ? 1 : 1 - Math.exp(-6.5 * p) * Math.cos(8.5 * p)), bump = (t, at, dur) => Math.sin(Math.PI * P(t, at, dur));
const rnd = (i, s = 1) => { const x = Math.sin(i * 127.1 + s * 311.7) * 43758.5453; return x - Math.floor(x); };
const wave = (t, i = 0) => Math.sin(t * 1.31 + i * 1.7) * .6 + Math.sin(t * 2.17 + i * 3.1) * .4;
// track(t, [[time, value, ease?], ...]): a value (number or array) through keys; the ease belongs to the arrival at that key (default io)
const track = (t, keys) => {
  if (t <= keys[0][0]) return keys[0][1];
  for (let i = 1; i < keys.length; i++) if (t < keys[i][0]) { const [a, u] = keys[i - 1], [b, v, e = io] = keys[i], p = e((t - a) / (b - a)); return Array.isArray(u) ? u.map((x, k) => mix(x, v[k], p)) : mix(u, v, p); }
  return keys[keys.length - 1][1];
};
const bare = (s) => String(s).replace(/[\u064B-\u0652\u200c«»"'.,،؛:؟?!…()]/g, '').replace(/ي/g, 'ی').replace(/ك/g, 'ک');
// word('فیلم‌ساز', n) = second at which it is heard (its n-th time in the film)
const word = (w, n = 0) => { const all = FILM.phrases.flatMap((p) => p.words).filter((x) => bare(x.w) === bare(w)); const hit = all[Math.min(n, all.length - 1)]; if (!hit) throw new Error('word not spoken: ' + w); return hit.t; };
const FX = [];
const sfx = (at, name, gain = 1, pitch = 1) => { FX.push({at: +at.toFixed(3), name, gain, pitch}); };
const el = (html, parent = document.getElementById('stage')) => { const d = document.createElement('div'); d.innerHTML = html.trim(); const e = d.firstElementChild; parent.appendChild(e); return e; };
const css = (e, o) => { for (const k in o) e.style[k] = typeof o[k] === 'number' && !['opacity', 'zIndex', 'fontWeight', 'lineHeight'].includes(k) ? o[k] + 'px' : o[k]; return e; };
const measure = (text, size, weight = 700) => { const c = measure.c ??= document.createElement('canvas').getContext('2d'); c.font = `${weight} ${size}px Film`; return c.measureText(text).width; };
const fit = (text, width, max, weight = 700) => Math.min(max, max * width / Math.max(1, measure(text, max, weight)));
// textBoxes('متن', {width, cell, weight, max}): the letters filled with rectangles. [{x,y,w,h}] in px of a text block of that width, y down, centred on (0,0); big boxes first
const textBoxes = (text, {width = 900, cell = 14, weight = 800, max = 9} = {}) => {
  const size = fit(text, width, 2000, weight), W = Math.ceil(width / cell) + 2, H = Math.ceil(size * 1.7 / cell), k = 6, c = document.createElement('canvas'); c.width = W * k; c.height = H * k;
  const g = c.getContext('2d', {willReadFrequently: true}); g.font = `${weight} ${size * k / cell}px Film`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.direction = 'rtl'; g.fillText(text, c.width / 2, c.height / 2);
  const d = g.getImageData(0, 0, c.width, c.height).data, on = [];
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { let s = 0; for (let j = 0; j < k; j++) for (let i = 0; i < k; i++) s += d[((y * k + j) * c.width + x * k + i) * 4 + 3]; on.push(s > k * k * 118); }
  const res = [];
  for (;;) {
    let best = null;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { if (!on[y * W + x]) continue; let lim = max; for (let h = 1; h <= max && y + h <= H; h++) { let w = 0; while (w < lim && x + w < W && on[(y + h - 1) * W + x + w]) w++; if (!w) break; lim = w; const v = w * h - Math.abs(w - h) * .2; if (!best || v > best.v) best = {x, y, w, h, v}; } }
    if (!best) break;
    for (let j = 0; j < best.h; j++) for (let i = 0; i < best.w; i++) on[(best.y + j) * W + best.x + i] = false;
    res.push({x: (best.x + best.w / 2 - W / 2) * cell, y: (best.y + best.h / 2 - H / 2) * cell, w: best.w * cell, h: best.h * cell});
  }
  const x0 = Math.min(...res.map((r) => r.x - r.w / 2)), x1 = Math.max(...res.map((r) => r.x + r.w / 2)), y0 = Math.min(...res.map((r) => r.y - r.h / 2)), y1 = Math.max(...res.map((r) => r.y + r.h / 2));
  return res.map((r) => ({...r, x: r.x - (x0 + x1) / 2, y: r.y - (y0 + y1) / 2}));
};
// ── solid things (three.js). Units are free; colours are CSS strings.
const mat = (color, o = {}) => new THREE.MeshStandardMaterial({color, roughness: .62, metalness: 0, ...o});
const mesh = (geo, m) => { const x = new THREE.Mesh(geo, m && m.isMaterial ? m : mat(m ?? '#ccc')); x.castShadow = x.receiveShadow = true; return x; };
// a box with rounded edges, centred on its middle
const rbox = (w, h, d, r, m) => {
  r = Math.min(r, w / 2.01, h / 2.01, d / 2.01); const s = new THREE.Shape(), a = w / 2 - r, b = h / 2 - r, e = r * .999;
  s.absarc(a, b, r - e + .0001, 0, Math.PI / 2); s.absarc(-a, b, r - e + .0001, Math.PI / 2, Math.PI); s.absarc(-a, -b, r - e + .0001, Math.PI, Math.PI * 1.5); s.absarc(a, -b, r - e + .0001, Math.PI * 1.5, Math.PI * 2);
  const g = new THREE.ExtrudeGeometry(s, {depth: Math.max(.0001, d - 2 * r), bevelEnabled: true, bevelThickness: r, bevelSize: e, bevelSegments: 4, curveSegments: 4}); g.translate(0, 0, -(d - 2 * r) / 2); return mesh(g, m);
};
const cyl = (r0, r1, h, m, n = 40) => mesh(new THREE.CylinderGeometry(r0, r1, h, n), m), ball = (r, m) => mesh(new THREE.SphereGeometry(r, 36, 24), m);
// a tube through points [[x,y,z],...]; make it once, or rebuild it each frame with rope.set(points)
const rope = (r, m, n = 60) => { const x = mesh(new THREE.BufferGeometry(), m); x.set = (pts) => { x.geometry.dispose(); x.geometry = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts.map((p) => new THREE.Vector3(...p))), n, r, 10); }; return x; };
// Persian text on a flat plate (width w in world units): for signs, plates, labels
const label = (text, w, {color = '#fff', weight = 800, bg = null, h = w * .34, pad = .1} = {}) => {
  const c = document.createElement('canvas'); c.width = 1024; c.height = Math.round(1024 * h / w); const g = c.getContext('2d'); if (bg) { g.fillStyle = bg; g.fillRect(0, 0, c.width, c.height); }
  g.font = `${weight} ${Math.min(c.height * .72, fit(text, 1024 * (1 - 2 * pad), 2000, weight))}px Film`; g.fillStyle = color; g.textAlign = 'center'; g.textBaseline = 'middle'; g.direction = 'rtl'; g.fillText(text, 512, c.height * .5);
  const x = new THREE.CanvasTexture(c); x.colorSpace = THREE.SRGBColorSpace; x.anisotropy = 8; const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshStandardMaterial({map: x, transparent: !bg, roughness: .6})); m.receiveShadow = true; return m;
};
// world3d({fov, sky, ground, key, fill, size}): scene + camera + a soft sun with shadows. sun: [x,y,z]. size: half width of the area that gets shadows
const world3d = ({fov = 32, sky = '#ffe9cf', ground = '#8a5a44', key = '#fff1dc', keyPower = 3.1, fill = 1.5, sun = [6, 11, 7], size = 12, parent} = {}) => {
  if (typeof fill !== 'number' || fill > 20) { sky = fill; fill = 1.5; } if (typeof keyPower !== 'number' || keyPower > 40) keyPower = 3.1; // a colour given where a strength belongs would burn the picture white
  const canvas = css(document.createElement('canvas'), {position: 'absolute', left: 0, top: 0, width: 1080, height: 1920}); (parent || document.getElementById('stage')).appendChild(canvas);
  const renderer = new THREE.WebGLRenderer({canvas, antialias: true, alpha: true, preserveDrawingBuffer: true}); renderer.setSize(1080, 1920, false); renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.05;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(fov, 1080 / 1920, .1, 400), light = new THREE.DirectionalLight(key, keyPower), hemi = new THREE.HemisphereLight(sky, ground, fill);
  light.position.set(...sun); light.castShadow = true; light.shadow.mapSize.set(2048, 2048); light.shadow.radius = 5; light.shadow.normalBias = .03; Object.assign(light.shadow.camera, {left: -size, right: size, top: size, bottom: -size, near: .1, far: 80}); scene.add(light, light.target, hemi);
  return {scene, camera, renderer, light, hemi, canvas, look: (pos, at, roll = 0) => { camera.position.set(...pos); camera.up.set(Math.sin(roll), Math.cos(roll), 0); camera.lookAt(...at); }, draw: () => renderer.render(scene, camera),
    screen: (x, y, z) => { const v = new THREE.Vector3(x, y, z).project(camera); return [(v.x + 1) * 540, (1 - v.y) * 960]; }};
};
Object.assign(window, {THREE, cl, mix, P, out, inn, io, spring, bump, rnd, wave, track, word, sfx, FX, el, css, measure, fit, textBoxes, mat, mesh, rbox, cyl, ball, rope, label, world3d});
await Promise.all([400, 500, 700, 800].map((w) => document.fonts.load(`${w} 40px Film`, 'بa1')));
