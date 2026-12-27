import React from 'react';
import {AbsoluteFill, Sequence, staticFile, useCurrentFrame, useVideoConfig, interpolate, continueRender, delayRender, getInputProps} from 'remotion';
import timing from './timing.json';
import fixes from './fixes.json';
import {THEME} from './theme';
import {SceneCtx, clamp} from './lib';
import {Backdrop} from './art';
import {SCENES} from './Scenes';

/* The film's frame: its own backdrop (art.tsx), every scene in its time window with the word clock `cue`, a slow push-in and a soft blurred exit.
   The narration audio is muxed after the render, so nothing here plays sound. */

type Al = {chars: string; starts: number[]} | null;
type SceneT = {id: string; text: string; start: number; dur: number; al: Al};

// Vowel marks are stripped from the scene code (they belong to the voice, not the screen) while the narration keeps them: words are found with the marks
// ignored on both sides, then mapped back to the narration's own character index.
const MARKS = /[\u064B-\u0652]/;
const makeCue = (text: string, dur: number, al: Al) => (s: string, occ = 0, offset = 0) => {
	const src = al ? al.chars : text;
	const map: number[] = [];
	let bare = '';
	for (let k = 0; k < src.length; k++) if (!MARKS.test(src[k])) { map.push(k); bare += src[k]; }
	const want = s.split('').filter((c) => !MARKS.test(c)).join('');
	let at = -1;
	let from = 0;
	for (let i = 0; i <= occ; i++) {
		at = want ? bare.indexOf(want, from) : -1;
		if (at < 0) break;
		from = at + 1;
	}
	const idx = at < 0 ? -1 : map[at];
	if (idx < 0) return Math.max(0, offset);
	if (al) return Math.max(0, (al.starts[idx] ?? 0) + offset);
	return Math.max(0, (idx / Math.max(1, src.length)) * dur + offset);
};

// The film's font under its own name AND under every other font name a writer may have used in the code ('hasti', 'doran'...): one consistent family, never a silent fallback to a system font.
const fontNames = [THEME.font, ...(((THEME as any).aliases as string[] | undefined) ?? [])];
const fontCss = fontNames.flatMap((name) => (THEME.faces as {file: string; weight: string}[]).map((f) => `@font-face{font-family:'${name}';font-weight:${f.weight};src:url('${staticFile('fonts/' + f.file)}') format('truetype');}`)).join('');

/* Layout fixes measured by the engine (fixes.json, per scene): a text block that overlaps another text, leaves the frame or sits under a drawing is moved,
   shrunk or raised. A block is the nearest positioned element around a text (not a full-frame layer), named by its own text, so the same block gets the
   same fix on every frame of the scene. The probe below names blocks the same way. */
const isLayer = (el: HTMLElement) => el.offsetWidth >= 1000 && el.offsetHeight >= 1800;
export const blockOf = (el: HTMLElement | null, root: HTMLElement): HTMLElement | null => {
	for (let e = el; e && e !== root; e = e.parentElement) {
		const pos = getComputedStyle(e).position;
		if ((pos === 'absolute' || pos === 'fixed') && !isLayer(e)) return e;
	}
	return null;
};
// A block's name: its own text; a block without text (a drawing, a photo) is named by its picture or by the shape of its markup, so it is found again on every frame.
export const blockKey = (el: Element) => {
	const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
	if (text) return text.slice(0, 80);
	const img = (el.tagName === 'IMG' ? el : el.querySelector('img')) as HTMLImageElement | null;
	if (img) return 'img:' + (img.getAttribute('src') || '').slice(-60);
	return 'g:' + el.tagName + ':' + Array.from(el.querySelectorAll('*')).slice(0, 40).map((e) => e.tagName.slice(0, 2)).join('');
};
const chainOf = (el: HTMLElement, root: HTMLElement) => {
	const keys: string[] = [];
	for (let e = el.parentElement; e && e !== root; e = e.parentElement) {
		const pos = getComputedStyle(e).position;
		if ((pos === 'absolute' || pos === 'fixed') && !isLayer(e)) keys.push(blockKey(e));
	}
	return keys;
};
type Fix = {dx?: number; dy?: number; s?: number; color?: string};
// Drawings placed inside one full-frame <svg> (the usual way scenes draw their icons) are moved one by one: each top-level part is named by the shape of its
// markup plus its place among parts of the same shape.
const isBigSvg = (g: Element) => { const r = g.getBoundingClientRect(); return r.width * r.height > 0.45 * 1080 * 1920; };
export const svgParts = (root: Element) => {
	const parts: {el: SVGGraphicsElement; key: string}[] = [];
	root.querySelectorAll('svg').forEach((svg, n) => {
		if (svg.ownerSVGElement || !isBigSvg(svg)) return;
		let kids = Array.from(svg.children).filter((c) => !['defs', 'style', 'title', 'desc'].includes(c.tagName.toLowerCase()));
		if (kids.length === 1 && kids[0].tagName.toLowerCase() === 'g') kids = Array.from(kids[0].children);
		const seen: Record<string, number> = {};
		kids.forEach((c) => {
			if (!['g', 'svg', 'image', 'use'].includes(c.tagName.toLowerCase())) return;   // a bare circle or path is a piece of a bigger drawing: never moved alone
			const sig = 'p' + n + ':' + c.tagName + ':' + Array.from(c.querySelectorAll('*')).slice(0, 40).map((e) => e.tagName.slice(0, 2)).join('');
			seen[sig] = (seen[sig] || 0) + 1;
			parts.push({el: c as SVGGraphicsElement, key: sig + '#' + seen[sig]});
		});
	});
	return parts;
};

const SceneWrap: React.FC<{id: string; dur: number; children: React.ReactNode; last: boolean}> = ({id, dur, children, last}) => {
	const f = useCurrentFrame();
	const {fps} = useVideoConfig();
	const t = f / fps;
	const out = last ? 0 : clamp((t - (dur - 0.28)) / 0.28);
	const zoom = interpolate(t, [0, Math.max(0.01, dur)], [1, 1.035]);
	const ref = React.useRef<HTMLDivElement>(null);
	const mine = ((fixes as any)[id] || {}) as Record<string, Fix>;
	const sceneFix = (mine['__scene'] || {}) as Fix;     // an almost empty scene: its whole content larger and centred
	React.useLayoutEffect(() => {
		const root = ref.current;
		if (!root || !Object.keys(mine).length) return;
		root.querySelectorAll<HTMLElement>('*').forEach((el) => {
			const pos = getComputedStyle(el).position;
			if (pos !== 'absolute' && pos !== 'fixed') return;
			const fix = mine[blockKey(el)];
			if (!fix || isLayer(el)) return;
			if (fix.dx || fix.dy) el.style.translate = `${fix.dx || 0}px ${fix.dy || 0}px`;
			if (fix.s && fix.s !== 1) { el.style.scale = String(fix.s); el.style.transformOrigin = 'center center'; }
		});
		// a pale text on a pale pill: "c:<block>|<text>" -> a colour that can be read
		if (Object.keys(mine).some((k) => k.startsWith('c:'))) {
			const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
			let node: Node | null;
			while ((node = walker.nextNode())) {
				const text = (node.textContent || '').trim();
				const el = node.parentElement;
				if (!text || !el) continue;
				const block = blockOf(el, root);
				const fix = block ? mine['c:' + blockKey(block) + '|' + text.slice(0, 40)] : undefined;
				if (fix && fix.color) el.style.setProperty('color', fix.color, 'important');
			}
		}
		// one line of a block (two lines of one headline on each other): "sub:<block>|<line>"
		const subs = Object.keys(mine).filter((k) => k.startsWith('sub:'));
		if (subs.length) root.querySelectorAll<HTMLElement>('*').forEach((el) => {
			const pos = getComputedStyle(el).position;
			if ((pos !== 'absolute' && pos !== 'fixed') || isLayer(el)) return;
			const head = 'sub:' + blockKey(el) + '|';
			Array.from(el.children).forEach((child) => {
				const fix = mine[head + blockKey(child)];
				if (fix && (fix.dx || fix.dy)) (child as HTMLElement).style.translate = `${fix.dx || 0}px ${fix.dy || 0}px`;
			});
		});
		svgParts(root).forEach(({el, key}) => {
			const fix = mine[key];
			if (fix && (fix.dx || fix.dy)) el.style.translate = `${fix.dx || 0}px ${fix.dy || 0}px`;
			if (fix && fix.s && fix.s !== 1) { el.style.transformBox = 'fill-box'; el.style.transformOrigin = 'center'; el.style.scale = String(fix.s); }
		});
	});
	return (
		// a plain div, not AbsoluteFill: AbsoluteFill hands over its element only after this layout effect has run, so the fixes were never applied
		<div ref={ref} data-scene={id} style={{position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, width: '100%', height: '100%', display: 'flex', flexDirection: 'column',
			opacity: 1 - out, transformOrigin: '540px 960px',
			transform: `translate(${(sceneFix.dx || 0)}px, ${(sceneFix.dy || 0)}px) scale(${(zoom + out * 0.06) * (sceneFix.s || 1)})`, filter: out > 0 ? `blur(${out * 18}px)` : undefined}}>
			{children}
		</div>
	);
};


/* Layout probe (stills only: render.mjs passes {probe: true}). Prints the on-screen box of every visible text so the engine can find text on text, text outside the frame
   and tiny text by measurement instead of by eye. One line: LAYOUT {"frame": n, "items": [...]}. */
const LayoutProbe: React.FC = () => {
	const frame = useCurrentFrame();
	const [h] = React.useState(() => delayRender('probe'));
	React.useEffect(() => {
		// measured only once the film's font is really there: with the fallback font every width was wrong and gave faults nobody can see (2026-12-24)
		let raf = 0;
		const measure = () => { raf = requestAnimationFrame(() => requestAnimationFrame(() => {
			try {
				const items: any[] = [];
				const partOf = new Map<Element, string>();
				document.querySelectorAll('[data-scene]').forEach((sceneEl) => svgParts(sceneEl).forEach(({el, key}) => partOf.set(el, key)));
				const partChain = (e: Element | null) => { const keys: string[] = []; for (; e; e = e.parentElement) { const k = partOf.get(e); if (k) keys.push(k); } return keys; };
				const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
				let node: Node | null;
				let id = 0;
				while ((node = walker.nextNode())) {
					const text = (node.textContent || '').trim();
					const el = node.parentElement;
					if (!text || !el || el.closest('style,script')) continue;
					let opacity = 1;
					for (let e: HTMLElement | null = el; e; e = e.parentElement) opacity *= parseFloat(getComputedStyle(e).opacity || '1');
					const range = document.createRange();
					range.selectNodeContents(node);
					const r = range.getBoundingClientRect();
					if (r.width < 2 || r.height < 2 || opacity < 0.5) continue;
					// how much of the text is painted over by something that is not part of it (a drawing in front of a headline)
					let covered = 0;
					const probes = [[0.15, 0.3], [0.5, 0.3], [0.85, 0.3], [0.15, 0.7], [0.5, 0.7], [0.85, 0.7]];
					for (const [fx, fy] of probes) {
						const top = document.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy);
						if (top && !el.contains(top) && !top.contains(el)) covered += 1;
					}
					const sceneEl = el.closest('[data-scene]') as HTMLElement | null;
					const block = sceneEl ? blockOf(el, sceneEl) : null;
					const br = block ? block.getBoundingClientRect() : null;
					let bg = '';
					for (let e: HTMLElement | null = el; e && !e.hasAttribute('data-scene'); e = e.parentElement) {
						const c = getComputedStyle(e).backgroundColor;
						if (c && c !== 'transparent' && !/rgba\(.*,\s*0\)$/.test(c)) { bg = c; break; }
					}
					let line: Element | null = null;
					if (block) for (let e: Element | null = el; e && e !== block; e = e.parentElement) if (e.parentElement === block) line = e;
					items.push({id: id++, text: text.slice(0, 40), scene: sceneEl ? sceneEl.getAttribute('data-scene') : null, line: line ? blockKey(line) : null, color: getComputedStyle(el).color, bg,
						block: block ? blockKey(block) : null, chain: [...(sceneEl ? chainOf(el, sceneEl) : []), ...partChain(el)], bx: br ? Math.round(br.left) : null, by: br ? Math.round(br.top) : null,
						bw: br ? Math.round(br.width) : null, bh: br ? Math.round(br.height) : null, x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height),
						size: parseFloat(getComputedStyle(el).fontSize), covered: covered / probes.length});
				}
				// pictures: photos, logos, icons and drawings (outermost svg), with the block that moves them; full-frame backdrops are left out
				const graphics: any[] = [];
				document.querySelectorAll<Element>('[data-scene] img, [data-scene] svg, [data-scene] canvas, [data-scene] video').forEach((g) => {
					if (g.tagName.toLowerCase() === 'svg' && (g as SVGSVGElement).ownerSVGElement) return;
					const r = g.getBoundingClientRect();
					if (r.width < 24 || r.height < 24 || r.width * r.height > 0.45 * 1080 * 1920) return;
					if (r.right < 0 || r.left > 1080 || r.bottom < 0 || r.top > 1920) return;
					let opacity = 1;
					for (let e: Element | null = g; e; e = e.parentElement) opacity *= parseFloat(getComputedStyle(e).opacity || '1');
					if (opacity < 0.5) return;
					const sceneEl = g.closest('[data-scene]') as HTMLElement;
					const host = (g.parentElement || sceneEl) as HTMLElement;
					const block = blockOf(g.tagName.toLowerCase() === 'svg' || g.tagName === 'IMG' ? (g as HTMLElement) : host, sceneEl) || blockOf(host, sceneEl);
					graphics.push({kind: g.tagName.toLowerCase() === 'img' || g.tagName.toLowerCase() === 'video' ? 'img' : 'svg', scene: sceneEl.getAttribute('data-scene'),
						block: block ? blockKey(block) : null, chain: chainOf(g as HTMLElement, sceneEl), x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)});
				});
				document.querySelectorAll<HTMLElement>('[data-scene]').forEach((sceneEl) => {
					svgParts(sceneEl).forEach(({el, key}) => {
						const r = el.getBoundingClientRect();
						if (r.width < 24 || r.height < 24 || r.width * r.height > 0.45 * 1080 * 1920) return;
						if (r.right < 0 || r.left > 1080 || r.bottom < 0 || r.top > 1920) return;
						let opacity = 1;
						for (let e: Element | null = el; e; e = e.parentElement) opacity *= parseFloat(getComputedStyle(e).opacity || '1');
						if (opacity < 0.5) return;
						graphics.push({kind: 'svg', scene: sceneEl.getAttribute('data-scene'), block: key, chain: chainOf(el as unknown as HTMLElement, sceneEl), x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)});
					});
				});
				const moved = Array.from(document.querySelectorAll<HTMLElement>('[data-scene] *')).filter((e) => e.style && e.style.translate).length;
				console.log('LAYOUT ' + JSON.stringify({frame, items, graphics, moved}));
			} catch (e) { console.log('LAYOUT_ERROR ' + String(e)); }
			continueRender(h);
		})); };
		Promise.all([400, 700, 900].map((w) => document.fonts.load(`${w} 40px ${THEME.font}`, 'سلام'))).then(() => document.fonts.ready).then(measure, measure);
		return () => cancelAnimationFrame(raf);
	}, [frame]);
	return null;
};

export const Main: React.FC = () => {
	const {fps} = useVideoConfig();
	const [h] = React.useState(() => delayRender('fonts'));
	React.useEffect(() => {
		Promise.all([400, 500, 700, 800, 900].map((w) => document.fonts.load(`${w} 40px ${THEME.font}`, 'سلام')))
			.then(() => document.fonts.ready)
			.then(() => continueRender(h))
			.catch(() => continueRender(h));
	}, [h]);
	const scenes = timing.scenes as SceneT[];
	return (
		<AbsoluteFill style={{background: THEME.background}}>
			<style>{fontCss}</style>
			<Backdrop />
			{(getInputProps() as any).probe ? <LayoutProbe /> : null}
			{scenes.map((s, i) => {
				const Comp = SCENES[i];
				if (!Comp) return null;
				const next = scenes[i + 1];
				const visEnd = next ? next.start + 0.12 : timing.total;
				const from = Math.round((i === 0 ? 0 : Math.max(0, s.start - 0.05)) * fps);
				const durF = Math.max(1, Math.round(visEnd * fps) - from);
				const sceneDur = durF / fps;
				const offset = s.start - from / fps;
				const cueBase = makeCue(s.text, s.dur, s.al);
				const cue = (str: string, occ = 0, off = 0) => cueBase(str, occ, off) + offset;
				return (
					<Sequence key={s.id} from={from} durationInFrames={durF} name={'scene ' + s.id}>
						<SceneCtx.Provider value={{dur: sceneDur, cue}}>
							<SceneWrap id={s.id} dur={sceneDur} last={!next}>
								<Comp />
							</SceneWrap>
						</SceneCtx.Provider>
					</Sequence>
				);
			})}
		</AbsoluteFill>
	);
};
