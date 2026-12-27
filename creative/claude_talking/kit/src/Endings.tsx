import React from 'react';
import {AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame} from 'remotion';

/* The endings after the last word, shared by the premium and the Talking 5 kits (each kit has its own copy of this file; the film's colours and
   face come in as `theme`). The engine PICKS a style for every video (data.cta.style / data.brand.motion) from what the video is about. */

export type Theme = {bg: string; ink: string; accent: string; accent2: string; font: string; W: number; H: number; fps: number; light: boolean};
export type CtaData = {text: string; at: number; dur: number; style?: string; lead?: string; key?: string; tail?: string};
export type BrandData = {name: string; title: string; logo: string; dark: boolean; at: number; motion?: string};

const clamp = (v: number, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const prog = (t: number, at: number, d: number) => clamp((t - at) / d);
const ease = (x: number) => 1 - Math.pow(1 - x, 3);
const text = (th: Theme, size: number, weight = 700, color?: string): React.CSSProperties => ({fontFamily: `${th.font}, Vazirmatn`, fontWeight: weight, fontSize: size, color: color ?? th.ink, direction: 'rtl', textAlign: 'center', lineHeight: 1.5});

export const splitCta = (cta: CtaData) => {
	const found = cta.text.match(/[«"“]([^»"”]{1,30})[»"”]/);
	const key = cta.key || (found ? found[1] : '');
	const rest = (found ? cta.text.replace(found[0], '·') : cta.text).replace(/\s+/g, ' ').trim().replace(/^·\s*/, '').replace(/\s*·$/, '');
	return {key, lead: cta.lead ?? (key ? 'زیر همین ویدیو بنویس' : ''), tail: cta.tail ?? rest};
};

const Plane: React.FC<{c: string; size: number}> = ({c, size}) => (
	<svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={c} strokeWidth={1.8} strokeLinejoin="round" strokeLinecap="round"><path d="M22 2 11 13" /><path d="M22 2 15 22l-4-9-9-4 20-7z" /></svg>
);
const Arrow: React.FC<{c: string; size: number}> = ({c, size}) => (
	<svg width={size} height={size * 1.3} viewBox="0 0 40 52" fill="none" stroke={c} strokeWidth={5} strokeLinejoin="round" strokeLinecap="round"><path d="M20 4v38" /><path d="M6 28l14 16 14-16" /></svg>
);

export const CtaEnding: React.FC<{cta: CtaData; th: Theme; hasLogo: boolean}> = ({cta, th, hasLogo}) => {
	const t = useCurrentFrameSec(th.fps);
	if (t < cta.at || t >= cta.at + cta.dur) return null;
	const u = t - cta.at;
	const inn = prog(u, 0, 0.45);
	const out = hasLogo ? 1 - prog(u, cta.dur - 0.4, 0.4) : 1;
	const {key, lead, tail} = splitCta(cta);
	const style = cta.style || 'card';
	const box: React.CSSProperties = {position: 'absolute', left: 0, top: 0, width: th.W, height: th.H, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 46, padding: '0 90px', boxSizing: 'border-box'};
	const frame = (children: React.ReactNode) => (
		<AbsoluteFill style={{opacity: Math.min(1, inn * 3) * out, background: th.bg}}><div style={box}>{children}</div></AbsoluteFill>
	);
	const pill = prog(u, 0.35, 0.5);

	if (style === 'bubble' && key) {                          // a comment box: the word is typed, send lights up
		const typed = Math.min(key.length, Math.floor(prog(u, 0.7, 1.1) * (key.length + 0.99)));
		const sent = prog(u, 2.0, 0.3);
		return frame(<>
			<div style={text(th, 46, 600)}>{lead}</div>
			<div style={{width: 860, display: 'flex', alignItems: 'center', gap: 22, padding: '26px 34px', borderRadius: 80, background: th.light ? '#fff' : 'rgba(255,255,255,0.1)', border: `3px solid ${th.accent}`, transform: `scale(${0.9 + 0.1 * inn})`, boxShadow: `0 0 ${40 * sent}px ${th.accent}55`}}>
				<div style={{...text(th, 78, 800, th.accent), flex: 1, textAlign: 'right'}}>{key.slice(0, typed)}<span style={{opacity: Math.floor(u * 2.4) % 2 ? 0 : 0.9}}>|</span></div>
				<div style={{width: 96, height: 96, borderRadius: '50%', background: th.accent, display: 'flex', alignItems: 'center', justifyContent: 'center', transform: `scale(${1 + 0.18 * sent * (1 - sent)})`, opacity: 0.45 + 0.55 * sent}}><Plane c={th.light ? '#fff' : th.bg} size={50} /></div>
			</div>
			<div style={{...text(th, 44, 600), maxWidth: 880, opacity: prog(u, 1.8, 0.5)}}>{tail}</div>
		</>);
	}
	if (style === 'dm' && key) {                              // the word is commented, then the link arrives as a direct message
		const bubble = ease(prog(u, 1.3, 0.5));
		return frame(<>
			<div style={text(th, 46, 600)}>{lead}</div>
			<div style={{...text(th, 120, 800, th.accent), padding: '4px 60px 16px', borderRadius: 70, border: `4px solid ${th.accent}`, opacity: pill, transform: `scale(${0.85 + 0.15 * pill})`}}>{key}</div>
			<div style={{width: 840, display: 'flex', alignItems: 'center', gap: 26, padding: '30px 38px', borderRadius: 44, background: th.light ? '#fff' : 'rgba(255,255,255,0.12)', border: `2px solid ${th.accent}66`, opacity: bubble, transform: `translateY(${(1 - bubble) * 70}px)`}}>
				<div style={{width: 84, height: 84, borderRadius: '50%', background: th.accent, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0}}><Plane c={th.light ? '#fff' : th.bg} size={44} /></div>
				<div style={{...text(th, 40, 600), flex: 1, textAlign: 'right'}}>{tail}</div>
			</div>
		</>);
	}
	if (style === 'stamp' && key) {                           // the word slams in with a shock ring
		const s = spring({frame: Math.round(Math.max(0, u - 0.3) * th.fps), fps: th.fps, config: {damping: 9, mass: 0.7, stiffness: 190}});
		const ring = prog(u, 0.45, 0.8);
		return frame(<>
			<div style={text(th, 46, 600, th.accent)}>{lead}</div>
			<div style={{position: 'relative', display: 'flex', alignItems: 'center', justifyContent: 'center'}}>
				<div style={{position: 'absolute', width: 420 + ring * 520, height: 420 + ring * 520, borderRadius: '50%', border: `${6 - 4 * ring}px solid ${th.accent}`, opacity: u > 0.45 ? 1 - ring : 0}} />
				<div style={{...text(th, 190, 900, th.accent), transform: `scale(${interpolate(s, [0, 1], [2.4, 1])}) rotate(${interpolate(s, [0, 1], [-9, -3])}deg)`, opacity: clamp(s * 3)}}>{key}</div>
			</div>
			<div style={{...text(th, 44, 600), maxWidth: 880, opacity: prog(u, 1.0, 0.5)}}>{tail}</div>
		</>);
	}
	if (style === 'arrow') {                                  // an arrow bounces down to the comments
		const bob = Math.sin(u * 7) * 14;
		return frame(<>
			<div style={{...text(th, 64, 800), maxWidth: 900}}>{key ? tail : cta.text}</div>
			{key ? <div style={{...text(th, 130, 800, th.accent), padding: '4px 56px 16px', borderRadius: 70, border: `4px solid ${th.accent}`, opacity: pill, transform: `scale(${0.85 + 0.15 * pill})`}}>{key}</div> : null}
			<div style={{transform: `translateY(${bob}px)`, opacity: prog(u, 0.9, 0.4)}}><Arrow c={th.accent} size={120} /></div>
			<div style={text(th, 44, 600)}>{lead}</div>
		</>);
	}
	return frame(<>                                             {/* card */}
		<div style={{...text(th, 46, 600), opacity: 0.85}}>{lead}</div>
		{key ? <div style={{...text(th, 150, 800, th.accent), padding: '12px 64px 22px', borderRadius: 999, border: `4px solid ${th.accent}`, transform: `scale(${0.8 + 0.2 * pill})`, opacity: pill}}>{key}</div> : null}
		<div style={{...text(th, key ? 44 : 60, 600), maxWidth: 880, opacity: prog(u, 0.7, 0.5)}}>{tail}</div>
	</>);
};

function useCurrentFrameSec(fps: number): number {
	return useCurrentFrame() / fps;
}

/** The logo ending for the styles other than the ring that the kits already draw: slam | orbit | wipe. */
export const LogoEnding: React.FC<{brand: BrandData; th: Theme}> = ({brand, th}) => {
	const t = useCurrentFrameSec(th.fps);
	if (!brand.logo || t < brand.at) return null;
	const u = t - brand.at;
	const motion = brand.motion || 'slam';
	const light = brand.dark;
	const bg = light ? 'radial-gradient(ellipse at 50% 45%, #ffffff 0%, #EAE3D8 78%)' : th.bg;
	const ink = light ? '#17130F' : '#fff';
	const bgIn = prog(u, 0, 0.3);
	const nameIn = prog(u, motion === 'wipe' ? 0.9 : 1.1, 0.6);
	let logoStyle: React.CSSProperties = {};
	let extra: React.ReactNode = null;
	const SIZE = 420;
	if (motion === 'slam') {
		const s = spring({frame: Math.round(u * th.fps), fps: th.fps, config: {damping: 10, mass: 0.8, stiffness: 170}});
		const ring = prog(u, 0.15, 0.9);
		logoStyle = {transform: `scale(${interpolate(s, [0, 1], [2.6, 1])})`, opacity: clamp(s * 3), filter: `blur(${(1 - clamp(s)) * 10}px)`};
		extra = <div style={{position: 'absolute', left: th.W / 2 - 250 - ring * 260, top: 860 - 250 - ring * 260, width: 500 + ring * 520, height: 500 + ring * 520, borderRadius: '50%', border: `${5 - 3.5 * ring}px solid ${th.accent}`, opacity: 1 - ring}} />;
	} else if (motion === 'orbit') {
		const settle = prog(u, 1.2, 0.7);
		const inl = ease(prog(u, 0.1, 0.6));
		logoStyle = {transform: `scale(${0.6 + 0.4 * inl})`, opacity: inl};
		extra = <>{[0, 1, 2].map(i => {
			const a = u * 4.2 + i * (Math.PI * 2 / 3), r = (300 - 110 * settle) * (1 - 0.15 * settle);
			return <div key={i} style={{position: 'absolute', left: th.W / 2 + Math.cos(a) * r - 17, top: 860 + Math.sin(a) * r - 17, width: 34, height: 34, borderRadius: '50%', background: i === 0 ? th.accent : th.accent2, opacity: 1 - settle * 0.9}} />;
		})}</>;
	} else {                                                   // wipe
		const w = ease(prog(u, 0.1, 0.8));
		logoStyle = {clipPath: `inset(0 ${(1 - w) * 100}% 0 0)`};
		extra = <div style={{position: 'absolute', left: th.W / 2 + SIZE / 2 - w * SIZE - 4, top: 860 - SIZE / 2, width: 8, height: SIZE, background: th.accent, opacity: w < 1 ? 1 : 0}} />;
	}
	return (
		<>
			<AbsoluteFill style={{opacity: bgIn, background: bg}} />
			{extra}
			<div style={{position: 'absolute', left: th.W / 2 - SIZE / 2, top: 860 - SIZE / 2, width: SIZE, height: SIZE, ...logoStyle}}>
				<Img src={staticFile(brand.logo)} style={{width: '100%', height: '100%', objectFit: 'contain'}} />
			</div>
			{brand.name || brand.title ? <div style={{position: 'absolute', left: 0, width: th.W, top: 1190, display: 'flex', flexDirection: 'column', alignItems: 'center', opacity: nameIn, transform: motion === 'wipe' ? `translateX(${(1 - nameIn) * 80}px)` : `translateY(${(1 - nameIn) * 30}px)`}}>
				{brand.name ? <div style={{...text(th, 68, 800, ink), whiteSpace: 'nowrap'}}>{brand.name}</div> : null}
				{brand.title ? <div style={{...text(th, 32, 600, ink), marginTop: 12, opacity: 0.78}}>{brand.title}</div> : null}
			</div> : null}
		</>
	);
};
