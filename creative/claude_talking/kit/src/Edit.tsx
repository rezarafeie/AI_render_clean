import React from 'react';
import {AbsoluteFill, Img, OffthreadVideo, Sequence, staticFile, useCurrentFrame, continueRender, delayRender, interpolate, spring} from 'remotion';
import data from './data.json';
import {CORAL, CORAL2, PAPER, PAPER_ALT, PAPER_END, PAPER_GRAPHIC, coralText, FA, H, INK, MONEY, NASKH, SERIF, SPLIT, W, prog, useSp, useT} from './ui';
import {OVERLAYS, GP} from './overlays';
import {CtaEnding, LogoEnding, type CtaData, type Theme} from './Endings';
import {GRAPHICS as WRITTEN} from './graphics';

/* The fixed engine of the talking-head reel: the speaker (face-tracked, punch on every jump cut), three layouts (full / split / graphic), the zoom-blur
   entry of every beat and the word-by-word captions. Everything per video comes from data.json and graphics.tsx. */

type Beat = {w: number; start: number; end: number; layout: 'full' | 'split' | 'graphic'; g: string | null; zoom: number | null; bg?: string; captions?: boolean; capY?: number};
const beats = data.beats as Beat[];
const cuts = data.cuts as number[];
const KW = data.kw as Record<string, number>;
const FPS = data.fps as number;
const SRC_W = data.video.w as number;
const SRC_H = data.video.h as number;
const GRAPHICS: Record<string, React.FC<GP>> = {...OVERLAYS, ...(WRITTEN as Record<string, React.FC<GP>>)};

const faceX = (t: number) => {
	const face = data.face as number[];
	if (!face.length) return SRC_W / 2;
	const i = t / data.faceStep;
	const a = Math.max(0, Math.min(face.length - 1, Math.floor(i)));
	const b = Math.min(face.length - 1, a + 1);
	return face[a] + (face[b] - face[a]) * (i - a);
};
type Brand = {name: string; title: string; logo: string; dark: boolean; at: number; motion?: string};
const BRAND = ((data as unknown as {brand?: Brand}).brand ?? null) as Brand | null;
const beatAt = (t: number) => beats.find((b) => t >= b.start && t < b.end) ?? beats[beats.length - 1];

/* -------- speaker video -------- */
const Speaker: React.FC<{b: Beat; mode: 'full' | 'split'}> = ({b, mode}) => {
	const f = useCurrentFrame();
	const abs = b.start + f / FPS;
	const startFrom = Math.round(b.start * FPS);
	const nCuts = cuts.filter((c) => c > b.start + 0.05 && c <= abs).length;      // alternate punch-in on every jump cut hides the jump
	const alt = nCuts % 2 === 1 ? 1.1 : 1;
	const push = 1 + 0.025 * (f / FPS);                                              // a slow live-camera push inside the beat
	const cx = faceX(abs) + (data.faceDx as number);
	const boxW = W;
	const boxH = mode === 'full' ? H : H - SPLIT;
	const base = mode === 'full' ? Math.max(boxW / SRC_W, boxH / SRC_H) : Math.max(boxW / SRC_W, boxH / (SRC_H * 0.74));
	const S = base * (b.zoom ?? (mode === 'full' ? 1.15 : 1)) * alt * push;
	const faceTargetY = mode === 'full' ? 700 : 330;
	const vw = SRC_W * S;
	const vh = SRC_H * S;
	const tx = Math.min(0, Math.max(boxW - vw, boxW / 2 - cx * S));
	const ty = Math.min(0, Math.max(boxH - vh, faceTargetY - (data.faceY as number) * S));
	return (
		<div style={{position: 'absolute', left: 0, top: 0, width: boxW, height: boxH, overflow: 'hidden'}}>
			<OffthreadVideo src={staticFile('cut.mp4')} startFrom={startFrom} muted style={{position: 'absolute', left: tx, top: ty, width: vw, height: vh, maxWidth: 'none'}} />
		</div>
	);
};

/* -------- backgrounds -------- */
const Leaves: React.FC = () => {
	const t = useT();
	return (
		<svg width={W} height={1100} style={{position: 'absolute', left: 0, top: 0, opacity: 0.08, filter: 'blur(14px)'}}>
			<g transform={`translate(${880 + Math.sin(t * 0.7) * 10},-60) rotate(${20 + Math.sin(t * 0.9) * 3})`} fill="#2d3a2a">
				{Array.from({length: 7}).map((_, i) => (
					<path key={i} d="M0,0 C60,80 70,220 0,330 C-70,220 -60,80 0,0 Z" transform={`rotate(${-70 + i * 22}) translate(0,40)`} />
				))}
			</g>
			<g transform={`translate(${60 + Math.sin(t * 0.5) * 8},120) rotate(${-30 + Math.sin(t * 0.8) * 2})`} fill="#2d3a2a">
				{Array.from({length: 5}).map((_, i) => (
					<path key={i} d="M0,0 C40,60 50,160 0,240 C-50,160 -40,60 0,0 Z" transform={`rotate(${-50 + i * 25}) translate(0,30)`} />
				))}
			</g>
		</svg>
	);
};

const isDark = (b: Beat) => b.bg === 'dark';
const Background: React.FC<{b: Beat}> = ({b}) => {
	if (isDark(b)) return <AbsoluteFill style={{background: 'radial-gradient(ellipse at 50% 40%, #1d1d20 0%, #0a0a0b 75%)'}} />;
	const color = b.bg === 'beige' ? PAPER_ALT : b.layout === 'graphic' ? PAPER_GRAPHIC : PAPER;
	return (
		<AbsoluteFill style={{background: `radial-gradient(ellipse 90% 70% at 50% 35%, #FFFFFF 0%, ${color} 70%)`}}>
			<Leaves />
		</AbsoluteFill>
	);
};

/* -------- beat -------- */
const BeatView: React.FC<{b: Beat; first: boolean}> = ({b, first}) => {
	const t = useT();
	const dur = b.end - b.start;
	const k = (i: number) => (KW[String(i)] ?? b.start) - b.start;
	const G = b.g ? GRAPHICS[b.g] : null;
	const sp = useSp(0, 16, 0.8);
	const e = first ? 1 : prog(t, 0, 0.22);                                           // every beat enters with a quick zoom-blur
	const wrap: React.CSSProperties = {transform: `scale(${1 + (1 - e) * 0.09})`, filter: e < 1 ? `blur(${(1 - e) * 14}px)` : undefined};
	if (b.layout === 'full') {
		return (
			<AbsoluteFill style={wrap}>
				<Speaker b={b} mode="full" />
				<AbsoluteFill style={{background: 'linear-gradient(180deg, rgba(0,0,0,0) 55%, rgba(0,0,0,0.45) 100%)'}} />
				{G && <G k={k} dur={dur} />}
			</AbsoluteFill>
		);
	}
	if (b.layout === 'graphic') {
		return (
			<AbsoluteFill style={wrap}>
				<Background b={b} />
				{G && <G k={k} dur={dur} />}
			</AbsoluteFill>
		);
	}
	return (
		<AbsoluteFill style={wrap}>
			<Background b={b} />
			<div style={{position: 'absolute', left: 0, top: 0, width: W, height: SPLIT}}>{G && <G k={k} dur={dur} />}</div>
			<div
				style={{
					position: 'absolute', left: 0, top: SPLIT, width: W, height: H - SPLIT, borderRadius: '64px 64px 0 0', overflow: 'hidden',
					boxShadow: '0 -20px 60px rgba(0,0,0,0.18)', transform: first ? undefined : `translateY(${(1 - sp) * 60}px)`,
				}}
			>
				<Speaker b={b} mode="split" />
			</div>
		</AbsoluteFill>
	);
};

/* -------- captions -------- */
type Cap = {s: number; e: number; words: {t: string; key: boolean; money: boolean}[]};
const isLatin = (s: string) => /[A-Za-z]/.test(s);

const Captions: React.FC = () => {
	const f = useCurrentFrame();
	const t = f / FPS;
	const c = (data.caps as Cap[]).find((x) => t >= x.s && t < x.e);
	if (!c) return null;
	const b = beatAt(t);
	if (b.captions === false) return null;
	const local = t - c.s;
	const s = Math.min(1, local / 0.12);
	const pop = 0.72 + 0.28 * (1 - Math.pow(1 - s, 3)) + (s >= 1 ? 0.04 * Math.exp(-(local - 0.12) * 18) : 0);
	const dark = b.layout === 'full' || isDark(b);
	const y = b.layout === 'full' ? 1500 : b.layout === 'split' ? SPLIT - 70 : b.capY ?? 1500;
	const base = b.layout === 'full' ? 96 : 84;
	return (
		<div style={{position: 'absolute', left: 40, width: W - 80, top: y, transform: `translateY(-50%) scale(${pop})`, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', alignItems: 'baseline', gap: 22, direction: 'rtl', opacity: Math.min(1, local / 0.05)}}>
			{c.words.map((w, i) => {
				const lat = isLatin(w.t);
				const style: React.CSSProperties = w.money
					? {color: MONEY, fontFamily: lat ? SERIF : NASKH, fontWeight: 900, fontSize: base * 1.3, textShadow: '0 0 30px rgba(59,227,122,0.55), 0 6px 18px rgba(0,0,0,0.6), 0 0 3px rgba(0,0,0,0.9)', WebkitTextStroke: dark ? '2px rgba(0,0,0,0.55)' : undefined}
					: w.key
						? dark
							? {color: '#fff', fontFamily: lat ? SERIF : NASKH, fontStyle: lat ? 'italic' : 'normal', fontWeight: 900, fontSize: base * 1.25, textShadow: '0 6px 22px rgba(0,0,0,0.6)'}
							: {...coralText, fontFamily: lat ? SERIF : NASKH, fontStyle: lat ? 'italic' : 'normal', fontWeight: 900, fontSize: base * 1.25, filter: 'drop-shadow(0 4px 10px rgba(232,112,90,0.25))'}
						: {color: dark ? '#fff' : INK, fontFamily: lat ? SERIF : FA, fontStyle: lat ? 'italic' : 'normal', fontWeight: 900, fontSize: base, textShadow: dark ? '0 4px 18px rgba(0,0,0,0.65), 0 0 2px rgba(0,0,0,0.8)' : 'none'};
				return (
					<span key={i} style={{lineHeight: 1.2, whiteSpace: 'nowrap', ...style}}>
						{w.t}
					</span>
				);
			})}
		</div>
	);
};

/* -------- the person's name and logo -------- */
// Bottom of the frame (under the captions, over the speaker): the logo centred, the name pill under it. After the last word the logo rises from that very
// spot to the centre, grows, gets a drawn ring and a glow, and the name settles under it.
const LOGO_S = 84;
const LOGO_Y = 1735;
const NAME_Y = 1838;
const nameStyle = (size: number, light: boolean, weight = 800): React.CSSProperties => ({fontFamily: `${FA}, Vazirmatn`, fontWeight: weight, fontSize: size,
	color: light ? INK : '#fff', whiteSpace: 'nowrap', lineHeight: 1.15});

/* The endings after the last word: a call to action, then the logo; the engine picks each one's style for this video. */
const CTA = ((data as unknown as {cta?: CtaData}).cta ?? null) as CtaData | null;
const ENDING_THEME: Theme = {bg: PAPER, ink: INK, accent: CORAL, accent2: CORAL2, font: FA, W, H, fps: FPS, light: true};

const BrandBar: React.FC = () => {
	const t = useCurrentFrame() / FPS;
	if (!BRAND || !(BRAND.name || BRAND.title)) return null;
	if (BRAND.logo && t >= BRAND.at) return null;
	const inn = prog(t, 0.6, 0.6);
	const light = BRAND.dark;              // a dark logo sits on a light strip
	return (
		<div style={{position: 'absolute', left: 0, width: W, top: (BRAND.logo ? NAME_Y : LOGO_Y + 40), transform: `translateY(${-50 + (1 - inn) * 60}%)`, opacity: inn, display: 'flex', justifyContent: 'center'}}>
			<div style={{display: 'flex', alignItems: 'baseline', gap: 14, direction: 'rtl', padding: '10px 30px', borderRadius: 999,
				background: light ? 'rgba(255,255,255,0.9)' : 'rgba(14,14,16,0.55)', boxShadow: '0 10px 30px rgba(0,0,0,0.25)',
				border: light ? '1px solid rgba(0,0,0,0.06)' : '1px solid rgba(255,255,255,0.14)'}}>
				{BRAND.name ? <div style={nameStyle(34, light)}>{BRAND.name}</div> : null}
				{BRAND.name && BRAND.title ? <div style={{...nameStyle(22, light, 600), opacity: 0.55}}>|</div> : null}
				{BRAND.title ? <div style={{...nameStyle(22, light, 600), opacity: 0.8}}>{BRAND.title}</div> : null}
			</div>
		</div>
	);
};

const BrandLogo: React.FC = () => {
	const t = useCurrentFrame() / FPS;
	if (!BRAND || !BRAND.logo || (BRAND.motion && BRAND.motion !== 'ring')) return null;
	const u = t - BRAND.at;                                   // seconds into the ending
	const inn = prog(t, 0.6, 0.6);
	const rise = u <= 0 ? 0 : spring({frame: Math.round(u * FPS), fps: FPS, config: {damping: 14, mass: 0.9, stiffness: 90}});
	const size = interpolate(rise, [0, 1], [LOGO_S, 420]);
	const cy = interpolate(rise, [0, 1], [LOGO_Y, 860]);
	const ring = u <= 0 ? 0 : prog(u, 0.55, 0.9);
	const glow = u <= 0 ? 0 : prog(u, 0.7, 0.8);
	const nameIn = u <= 0 ? 0 : prog(u, 1.15, 0.6);
	const bgIn = u <= 0 ? 0 : prog(u, 0, 0.35);
	const light = BRAND.dark;
	const R = 262;
	const C = 2 * Math.PI * R;
	const disc = u <= 0;                                       // in the strip: on a small disc so it reads on any picture
	return (
		<>
			{u > 0 ? <AbsoluteFill style={{opacity: bgIn, background: light ? `radial-gradient(ellipse at 50% 45%, #ffffff 0%, ${PAPER_END} 75%)` : 'radial-gradient(ellipse at 50% 45%, #232328 0%, #0a0a0b 75%)'}} /> : null}
			{u > 0 ? <svg width={W} height={H} style={{position: 'absolute', left: 0, top: 0}}>
				<circle cx={W / 2} cy={860} r={R} fill="none" stroke={light ? INK : '#fff'} strokeOpacity={0.85} strokeWidth={5} strokeLinecap="round"
					strokeDasharray={C} strokeDashoffset={C * (1 - ring)} transform={`rotate(-90 ${W / 2} 860)`} />
				<circle cx={W / 2} cy={860} r={R + 36} fill="none" stroke={light ? INK : '#fff'} strokeOpacity={0.18 * ring} strokeWidth={2} />
			</svg> : null}
			<div style={{position: 'absolute', left: W / 2 - size / 2, top: cy - size / 2, width: size, height: size, opacity: inn,
				transform: `scale(${disc ? 0.6 + 0.4 * inn : 1}) rotate(${u > 0 ? (1 - rise) * -10 : 0}deg)`,
				borderRadius: '50%', background: disc ? (light ? 'rgba(255,255,255,0.9)' : 'rgba(14,14,16,0.55)') : 'transparent',
				boxShadow: disc ? '0 10px 30px rgba(0,0,0,0.25)' : undefined,
				filter: glow > 0 ? `drop-shadow(0 0 ${30 * glow}px ${light ? 'rgba(0,0,0,0.25)' : 'rgba(255,255,255,0.5)'})` : undefined}}>
				<Img src={staticFile(BRAND.logo)} style={{position: 'absolute', inset: disc ? '12%' : 0, width: disc ? '76%' : '100%', height: disc ? '76%' : '100%', objectFit: 'contain'}} />
			</div>
			{u > 0 && (BRAND.name || BRAND.title) ? <div style={{position: 'absolute', left: 0, width: W, top: 1210, display: 'flex', flexDirection: 'column', alignItems: 'center',
				opacity: nameIn, transform: `translateY(${(1 - nameIn) * 30}px)`}}>
				{BRAND.name ? <div style={nameStyle(66, light)}>{BRAND.name}</div> : null}
				{BRAND.title ? <div style={{...nameStyle(32, light, 600), marginTop: 12, opacity: 0.75, direction: 'rtl'}}>{BRAND.title}</div> : null}
			</div> : null}
		</>
	);
};

const AR = 'unicode-range:U+0600-06FF,U+0750-077F,U+200C-200E,U+FB50-FDFF,U+FE70-FEFF;';
const LA = 'unicode-range:U+0000-00FF,U+2000-206F;';
const face = (family: string, weight: number, file: string, extra = '') =>
	`@font-face{font-family:'${family}';font-weight:${weight};${extra}src:url('${staticFile('fonts/' + file)}') format('woff2');}`;
const FACES = [
	...[600, 700, 800, 900].map((w) => face('Vazirmatn', w, `vazirmatn-arabic-${w}-normal.woff2`, AR)),
	...[600, 700, 800, 900].map((w) => face('Vazirmatn', w, `vazirmatn-latin-${w}-normal.woff2`, LA)),
	face('Noto Naskh Arabic', 700, 'noto-naskh-arabic-arabic-700-normal.woff2'),
	`@font-face{font-family:'Doran';font-weight:100 900;src:url('${staticFile('fonts/doran.ttf')}') format('truetype');}`,
	face('Playfair Display', 800, 'playfair-display-latin-800-italic.woff2', 'font-style:italic;'),
	face('Playfair Display', 900, 'playfair-display-latin-900-italic.woff2', 'font-style:italic;'),
].join('\n');

export const Edit: React.FC = () => {
	const [h] = React.useState(() => delayRender('fonts'));
	React.useEffect(() => {
		Promise.all([
			document.fonts.load('900 40px Doran', 'سلام'),
			document.fonts.load('700 40px Doran', 'سلام'),
			document.fonts.load('600 40px Doran', 'سلام'),
			document.fonts.load('700 40px "Noto Naskh Arabic"', 'سلام'),
			document.fonts.load('italic 900 40px "Playfair Display"', 'SaaS'),
			document.fonts.load('italic 800 40px "Playfair Display"', 'SaaS'),
		])
			.then(() => document.fonts.ready)
			.then(() => continueRender(h))
			.catch(() => continueRender(h));
	}, [h]);
	return (
		<AbsoluteFill style={{background: '#000'}}>
			<style>{FACES}</style>
			{beats.map((b, i) => {
				const from = Math.round(b.start * FPS);
				const d = Math.max(1, Math.round(b.end * FPS) - from);
				return (
					<Sequence key={i} from={from} durationInFrames={d} name={`${b.layout}:${b.g ?? ''}`}>
						<BeatView b={b} first={i === 0} />
					</Sequence>
				);
			})}
			<Captions />
			<BrandBar />
			{CTA ? <CtaEnding cta={CTA} th={ENDING_THEME} hasLogo={Boolean(BRAND && BRAND.logo)} /> : null}
			<BrandLogo />
			{BRAND && BRAND.logo && BRAND.motion && BRAND.motion !== 'ring' ? <LogoEnding brand={BRAND} th={{...ENDING_THEME, bg: PAPER_END}} /> : null}
		</AbsoluteFill>
	);
};
