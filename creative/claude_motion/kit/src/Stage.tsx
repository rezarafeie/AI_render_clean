import React from 'react';
import {interpolate, spring, Easing, useCurrentFrame, useVideoConfig} from 'remotion';
import {evolvePath} from '@remotion/paths';
import {G, GL, GD, INK, MUTED, FONT, clamp, easeInOut, easeOut, prog, useT, useScene, Txt, Words, Pill, Abs, fa, CountryMap, RegionMap, WorldMap} from './lib';

/* Plays one scene from data (creative/claude_motion/stage.py): which drawn element, text, map or line is where, and what it does on which spoken word.
   The model writes only that data; this file is the only scene code, so a scene can never fail to build. */
type At = number | {c: string; n?: number; o?: number};
type Key = {at: At; dur?: number; ease?: string; x?: number; y?: number; w?: number; rot?: number; o?: number; p?: number; on?: string; by?: string};
type Item = Key & {id: string; art?: string; text?: string; count?: number[]; map?: string | string[]; draw?: string; enter?: string; until?: At; moves?: Key[]; flip?: boolean;
	idle?: number; size?: number; weight?: number; color?: string; hl?: string[]; pill?: boolean; suffix?: string; prefix?: string; h?: number; highlight?: string[]; width?: number};
export type SceneData = {items: Item[]; cam?: {at: At; dur?: number; x?: number; y?: number; s?: number}[]};
type Meta = Record<string, {aspect: number; anchors: Record<string, [number, number]>}>;
type Box = {x: number; y: number; w: number; rot: number; o: number; p: number};

const EASES: Record<string, (x: number) => number> = {smooth: easeInOut, out: easeOut, snap: Easing.out(Easing.back(1.7)), fall: Easing.bezier(0.5, 0, 0.9, 0.4), linear: (x) => x};
const COLORS: Record<string, string> = {ink: INK, accent: G, light: GL, dark: GD, muted: MUTED};
const lerp = (a: number, b: number, q: number) => a + (b - a) * q;

export const Stage: React.FC<{scene: SceneData; art: any}> = ({scene, art}) => {
	const t = useT();
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {cue} = useScene();
	const meta = art.META as Meta;
	const time = (at: At | undefined) => (at === undefined ? 0 : typeof at === 'number' ? at : cue(at.c, at.n || 0, at.o || 0));
	const byId: Record<string, Item> = {};
	scene.items.forEach((i) => { byId[i.id] = i; });

	// an anchor of an element, as an offset from the element's centre in frame pixels
	const anchor = (item: Item, name: string | undefined, b: {w: number; rot: number}) => {
		const m = meta[item.art || ''];
		const a = m && name ? m.anchors[name] : undefined;
		if (!m || !a) return {x: 0, y: 0};
		const dx = ((a[0] - 500) / 1000) * b.w * (item.flip ? -1 : 1);
		const dy = ((a[1] - 500 / m.aspect) / 1000) * b.w;
		const r = (b.rot * Math.PI) / 180;
		return {x: dx * Math.cos(r) - dy * Math.sin(r), y: dx * Math.sin(r) + dy * Math.cos(r)};
	};
	const place = (item: Item, key: Key, b: {w: number; rot: number}, depth: number) => {
		if (!key.on) return key.x === undefined && key.y === undefined ? null : {x: key.x, y: key.y};
		const [id, name] = key.on.split('.');
		const target = byId[id];
		if (!target || target === item || depth > 3) return null;
		const tb = state(target, depth + 1);
		const ta = anchor(target, name, tb);
		const own = anchor(item, key.by, b);
		return {x: tb.x + ta.x - own.x + (key.x || 0), y: tb.y + ta.y - own.y + (key.y || 0)};       // with `on`, x and y are extra pixels from the contact point
	};
	const state = (item: Item, depth = 0): Box => {
		const b: Box = {x: 540, y: 1000, w: item.w ?? 760, rot: item.rot ?? 0, o: item.o ?? 1, p: item.p ?? 0};
		const moves = (item.moves || []).map((k) => ({k, at: time(k.at)})).sort((m, n) => m.at - n.at);
		const steps = moves.map(({k, at}) => {
			const q = clamp((t - at) / Math.max(0.05, k.dur ?? 0.6));
			return {k, q: q <= 0 ? 0 : (EASES[k.ease || 'smooth'] || easeInOut)(q)};
		});
		steps.forEach(({k, q}) => {
			(['w', 'rot', 'o', 'p'] as const).forEach((c) => { const v = k[c]; if (v !== undefined) b[c] = lerp(b[c], v, c === 'o' || c === 'p' ? clamp(q) : q); });
		});
		const first = place(item, item, b, depth);
		if (first) { b.x = first.x ?? b.x; b.y = first.y ?? b.y; }
		steps.forEach(({k, q}) => {
			if (q === 0) return;
			const to = place(item, k, b, depth);
			if (to) { b.x = lerp(b.x, to.x ?? b.x, q); b.y = lerp(b.y, to.y ?? b.y, q); }
		});
		return b;
	};
	const entrance = (item: Item) => {
		const at = time(item.at);
		const s = spring({frame: frame - at * fps, fps, config: {damping: 14, mass: 0.8, stiffness: 120}});
		const far = 1 - s;
		const e = item.enter || 'pop';
		const out = item.until === undefined ? 0 : prog(t, time(item.until), 0.35, easeInOut);
		const show = (e === 'none' ? (t >= at ? 1 : 0) : prog(t, at, 0.28)) * (1 - out);
		const move = e === 'rise' ? [0, far * 900] : e === 'drop' ? [0, -far * 900] : e === 'left' ? [-far * 900, 0] : e === 'right' ? [far * 900, 0] : [0, 0];
		const scale = (e === 'pop' ? 0.4 + 0.6 * s : e === 'zoom' ? 1 + 0.6 * far : 1) * (1 - 0.12 * out);
		return {show, dx: move[0], dy: move[1], scale};
	};
	const color = (c: string | undefined, fallback: string) => (c ? COLORS[c] || c : fallback);

	const cam = {x: 540, y: 960, s: 1};
	(scene.cam || []).forEach((k) => {
		const q = easeInOut(clamp((t - time(k.at)) / Math.max(0.05, k.dur ?? 1)));
		cam.x = lerp(cam.x, k.x ?? cam.x, q); cam.y = lerp(cam.y, k.y ?? cam.y, q); cam.s = lerp(cam.s, k.s ?? cam.s, q);
	});

	const pictures = scene.items.filter((i) => i.art || i.map || i.draw);
	const texts = scene.items.filter((i) => !i.art && !i.map && !i.draw);
	return (
		<>
			<div style={{position: 'absolute', left: 0, top: 0, width: 1080, height: 1920, transformOrigin: '0 0',
				transform: cam.s === 1 ? undefined : `translate(${540 - cam.x * cam.s}px, ${960 - cam.y * cam.s}px) scale(${cam.s})`}}>
				{pictures.map((item, n) => {
					const {show, dx, dy, scale} = entrance(item);
					if (show <= 0.001) return null;
					if (item.draw) {
						const q = prog(t, time(item.at), item.dur ?? 0.8, easeInOut);
						const ev = evolvePath(q, item.draw);
						return (
							<svg key={item.id} width={1080} height={1920} style={{position: 'absolute', left: 0, top: 0, opacity: show, pointerEvents: 'none'}}>
								<path d={item.draw} fill="none" stroke={color(item.color, G)} strokeWidth={item.width ?? 12} strokeLinecap="round" strokeLinejoin="round"
									strokeDasharray={ev.strokeDasharray} strokeDashoffset={ev.strokeDashoffset} />
							</svg>
						);
					}
					const b = state(item);
					if (item.map) {
						const h = item.h ?? b.w;
						const names = Array.isArray(item.map) ? item.map : [item.map];
						const common = {w: b.w, h, x: b.w / 2, y: h / 2, at: time(item.at)};
						return (
							<div key={item.id} style={{position: 'absolute', left: b.x - b.w / 2, top: b.y - h / 2, width: b.w, height: h, opacity: show * b.o}}>
								{names[0].toLowerCase() === 'world' ? <WorldMap highlight={item.highlight} {...common} />
									: names.length > 1 ? <RegionMap names={names} highlight={item.highlight} {...common} /> : <CountryMap name={names[0]} {...common} />}
							</div>
						);
					}
					const Comp = art[item.art as string] as React.FC<any> | undefined;
					const m = meta[item.art as string];
					if (!Comp || !m) return null;
					const h = b.w / m.aspect;
					const amp = item.idle ?? 7;
					return (
						<div key={item.id} style={{position: 'absolute', left: b.x - b.w / 2 + dx, top: b.y - h / 2 + dy, width: b.w, height: h, opacity: show * b.o,
							transform: `translateY(${Math.sin(t * 1.7 + n * 1.9) * amp}px) rotate(${b.rot}deg) scale(${scale * (item.flip ? -1 : 1)}, ${scale})`}}>
							<Comp w={b.w} p={clamp(b.p)} t={t} />
						</div>
					);
				})}
			</div>
			{texts.map((item) => {
				const at = time(item.at);
				const out = item.until === undefined ? 0 : prog(t, time(item.until), 0.3, easeInOut);
				if (out >= 0.999 || t < at - 0.05) return null;
				const size = item.size ?? 110;
				const weight = item.weight ?? (size >= 90 ? 900 : 700);
				const b = state(item);
				let body: React.ReactNode;
				if (item.count) {
					const [from, to] = item.count;
					const v = interpolate(prog(t, at, item.dur ?? 1.2, easeOut), [0, 1], [from, to]);
					const whole = Number.isInteger(from) && Number.isInteger(to);
					const label = fa(whole ? Math.round(v).toLocaleString('en-US').replace(/,/g, '٬') : v.toFixed(1).replace('.', '٫'));
					body = <Txt at={at} size={size} weight={weight} color={color(item.color, G)} from="scale">{(item.prefix || '') + label + (item.suffix || '')}</Txt>;
				} else {
					const lines = (item.text || '').split('\n');
					let k = 0;
					body = item.pill ? <Pill at={at} size={size}>{lines.join(' ')}</Pill> : lines.map((line, i) => {
						const start = at + k * 0.1;
						k += line.split(' ').length;
						return size >= 80 || item.hl?.length
							? <Words key={i} text={line} at={start} size={size} weight={weight} stagger={0.1} style={{lineHeight: 1.3}} color={color(item.color, INK)} hl={item.hl || []} />
							: <Txt key={i} at={start} size={size} weight={weight} color={color(item.color, INK)}>{line}</Txt>;
					});
				}
				return <Abs key={item.id} x={b.x} y={b.y} style={{opacity: (1 - out) * b.o, marginTop: -out * 24, fontFamily: FONT}}>{body}</Abs>;
			})}
		</>
	);
};
