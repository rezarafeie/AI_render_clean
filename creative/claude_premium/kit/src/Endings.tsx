import React from 'react';
import {AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame} from 'remotion';

/* The endings after the last word, shared by the premium and the Talking 5 kits (each kit has its own copy of this file; the film's colours and
   face come in as `theme`). The engine PICKS a style for every video (data.cta.style / data.brand.motion) from what the video is about. */

export type Theme = {bg: string; ink: string; accent: string; accent2: string; font: string; W: number; H: number; fps: number; light: boolean};
export type CtaData = {text: string; at: number; dur: number; style?: string; lead?: string; key?: string; tail?: string};
export type BrandData = {name: string; title: string; logo: string; dark: boolean; at: number; motion?: string; wordmark?: boolean};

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

const sp = (u: number, at: number, th: Theme, damping = 13, stiffness = 120) =>
	spring({frame: Math.round(Math.max(0, u - at) * th.fps), fps: th.fps, config: {damping, mass: 0.8, stiffness}});
const fitSize = (chars: number, base: number, floor = 0.42) => Math.round(base * Math.max(floor, Math.min(1, 7 / Math.max(chars, 7))));

/* The call to action. It GROWS out of the film (the picture dims and blurs under it, no cut), every part arrives on its own beat, nothing is wider than the frame
   (long words shrink to fit), and it leaves into the logo ending (or the end of the film) by fading its content over its own background. */
export const CtaEnding: React.FC<{cta: CtaData; th: Theme; hasLogo: boolean}> = ({cta, th, hasLogo}) => {
	const t = useCurrentFrameSec(th.fps);
	if (t < cta.at || t >= cta.at + cta.dur) return null;
	const u = t - cta.at;
	const inn = ease(prog(u, 0, 0.7));
	const leave = 1 - ease(prog(u, cta.dur - 0.45, 0.4));
	const {key, lead, tail} = splitCta(cta);
	const style = cta.style || 'card';
	const pulse = 0.5 + 0.5 * Math.sin(u * 2.2);
	const accent = th.accent;
	const ink = th.ink;
	const glass = th.light ? 'rgba(255,255,255,0.82)' : 'rgba(255,255,255,0.09)';
	const lineIn = ease(prog(u, 0.35, 0.5));
	const leadRow = lead ? (
		<div style={{display: 'flex', alignItems: 'center', gap: 26, opacity: ease(prog(u, 0.3, 0.5)), transform: `translateY(${(1 - ease(prog(u, 0.3, 0.5))) * 26}px)`}}>
			<i style={{display: 'block', width: 110 * lineIn, height: 4, borderRadius: 2, background: `linear-gradient(90deg, transparent, ${accent})`}} />
			<div style={{...text(th, fitSize(lead.length, 52, 0.62), 700, ink), maxWidth: 700, textAlign: 'center', lineHeight: 1.35}}>{lead}</div>
			<i style={{display: 'block', width: 110 * lineIn, height: 4, borderRadius: 2, background: `linear-gradient(270deg, transparent, ${accent})`}} />
		</div>
	) : null;
	const tailRow = tail ? (
		<div style={{...text(th, fitSize(tail.length * 0.5, 46, 0.7), 600, ink), maxWidth: 860, textAlign: 'center', lineHeight: 1.45, opacity: 0.92 * ease(prog(u, 1.2, 0.5)), transform: `translateY(${(1 - ease(prog(u, 1.2, 0.5))) * 22}px)`}}>{tail}</div>
	) : null;
	const frame = (children: React.ReactNode) => (
		<AbsoluteFill style={{pointerEvents: 'none'}}>
			<AbsoluteFill style={{opacity: inn, background: th.bg, backdropFilter: `blur(${inn * 26}px)`}} />
			<AbsoluteFill style={{opacity: inn * (0.16 + 0.1 * pulse), background: `radial-gradient(ellipse 70% 38% at 50% 50%, ${accent} 0%, transparent 70%)`}} />
			<div style={{position: 'absolute', left: 0, top: 0, width: th.W, height: th.H, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 58, opacity: inn * leave, padding: '0 70px', boxSizing: 'border-box'}}>{children}</div>
		</AbsoluteFill>
	);
	const keySize = fitSize(key.length, 150, 0.4);

	if (style === 'bubble' && key) {                          // a comment composer: the word is typed, send lights up
		const typed = Math.min(key.length, Math.floor(prog(u, 0.9, 1.2) * (key.length + 0.99)));
		const sent = prog(u, 2.3, 0.35);
		const rise = sp(u, 0.45, th);
		return frame(<>
			{leadRow}
			<div style={{width: 900, display: 'flex', alignItems: 'center', gap: 22, padding: '26px 34px', borderRadius: 90, background: glass, border: `3px solid ${accent}`, boxShadow: `0 0 ${50 + 30 * pulse}px ${accent}55`, transform: `translateY(${(1 - rise) * 90}px) scale(${0.92 + 0.08 * rise})`, opacity: clamp(rise * 2)}}>
				<div style={{...text(th, fitSize(key.length, 84, 0.5), 800, accent), flex: 1, textAlign: 'right', whiteSpace: 'nowrap'}}>{key.slice(0, typed)}<span style={{opacity: Math.floor(u * 2.4) % 2 ? 0 : 0.9}}>|</span></div>
				<div style={{width: 100, height: 100, borderRadius: '50%', background: accent, display: 'flex', alignItems: 'center', justifyContent: 'center', transform: `scale(${1 + 0.22 * sent * (1 - sent)})`, boxShadow: sent > 0 ? `0 0 ${50 * sent}px ${accent}` : undefined}}><Plane c={th.light ? '#fff' : th.bg} size={50} /></div>
			</div>
			{tailRow}
		</>);
	}
	if (style === 'dm' && key) {                              // the word is commented, then the link arrives as a direct message
		const pop = sp(u, 0.5, th);
		const bubble = ease(prog(u, 1.5, 0.5));
		return frame(<>
			{leadRow}
			<div style={{...text(th, keySize, 800, accent), padding: '2px 64px 18px', borderRadius: 80, border: `4px solid ${accent}`, background: `${accent}1f`, boxShadow: `0 0 ${60 + 30 * pulse}px ${accent}55`, opacity: clamp(pop * 2), transform: `scale(${0.7 + 0.3 * pop})`, whiteSpace: 'nowrap'}}>{key}</div>
			<div style={{width: 860, display: 'flex', alignItems: 'center', gap: 26, padding: '30px 38px', borderRadius: 48, background: glass, border: `2px solid ${accent}77`, opacity: bubble, transform: `translateY(${(1 - bubble) * 70}px)`, boxSizing: 'border-box'}}>
				<div style={{width: 88, height: 88, borderRadius: '50%', background: accent, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0}}><Plane c={th.light ? '#fff' : th.bg} size={46} /></div>
				<div style={{...text(th, 40, 600), flex: 1, textAlign: 'right', lineHeight: 1.4}}>{tail || 'لینک برایت در دایرکت می‌آید'}</div>
			</div>
		</>);
	}
	if (style === 'stamp' && key) {                           // the word slams in; sparks fly out around it, clear of the text
		const s = sp(u, 0.5, th, 9, 190);
		const burst = prog(u, 0.6, 0.9);
		const shine = prog(u, 1.3, 0.9);
		return frame(<>
			{leadRow}
			<div style={{position: 'relative', display: 'flex', alignItems: 'center', justifyContent: 'center', width: 900, height: 360}}>
				{Array.from({length: 14}).map((_, i) => {
					const a = (i / 14) * Math.PI * 2, r0 = 250 + burst * 150, r1 = r0 + 46 * (1 - burst);
					return <div key={i} style={{position: 'absolute', left: 450 + Math.cos(a) * r0 * 0.92, top: 180 + Math.sin(a) * r0 * 0.5, width: Math.max(2, (r1 - r0)), height: 6, borderRadius: 3, background: accent, opacity: u > 0.6 ? 1 - burst : 0, transform: `rotate(${a}rad)`}} />;
				})}
				<div style={{...text(th, fitSize(key.length, 200, 0.4), 900, accent), whiteSpace: 'nowrap', transform: `scale(${interpolate(s, [0, 1], [2.4, 1])}) rotate(${interpolate(s, [0, 1], [-9, -3])}deg)`, opacity: clamp(s * 3), textShadow: `0 0 ${40 + 30 * pulse}px ${accent}88`,
					backgroundImage: `linear-gradient(105deg, ${accent} ${shine * 120 - 30}%, #ffffffcc ${shine * 120 - 15}%, ${accent} ${shine * 120}%)`, WebkitBackgroundClip: 'text', color: 'transparent'}}>{key}</div>
			</div>
			{tailRow}
		</>);
	}
	if (style === 'arrow') {                                  // an arrow bounces down to the comments
		const bob = Math.sin(u * 7) * 16;
		const pop = sp(u, 0.5, th);
		return frame(<>
			{leadRow}
			{key ? <div style={{...text(th, keySize, 800, accent), padding: '2px 60px 18px', borderRadius: 80, border: `4px solid ${accent}`, background: `${accent}1f`, boxShadow: `0 0 ${60 + 30 * pulse}px ${accent}55`, opacity: clamp(pop * 2), transform: `scale(${0.75 + 0.25 * pop})`, whiteSpace: 'nowrap'}}>{key}</div> : <div style={{...text(th, 66, 800), textAlign: 'center', maxWidth: 880, lineHeight: 1.4}}>{cta.text}</div>}
			<div style={{transform: `translateY(${bob}px)`, opacity: ease(prog(u, 1.0, 0.4))}}><Arrow c={accent} size={130} /></div>
			{tailRow}
		</>);
	}
	const pop = sp(u, 0.5, th);                               // card
	const sweep = prog(u, 1.2, 1.0);
	return frame(<>
		{leadRow}
		{key ? <div style={{position: 'relative', overflow: 'hidden', ...text(th, keySize, 800, accent), padding: '10px 72px 24px', borderRadius: 999, border: `4px solid ${accent}`, background: `${accent}1f`, boxShadow: `0 0 ${60 + 30 * pulse}px ${accent}55`, transform: `scale(${0.7 + 0.3 * pop})`, opacity: clamp(pop * 2), whiteSpace: 'nowrap'}}>
			{key}
			<div style={{position: 'absolute', top: 0, bottom: 0, width: 140, left: `${sweep * 140 - 20}%`, background: 'linear-gradient(100deg, transparent, rgba(255,255,255,0.35), transparent)', transform: 'skewX(-20deg)'}} />
		</div> : null}
		{tailRow}
	</>);
};

function useCurrentFrameSec(fps: number): number {
	return useCurrentFrame() / fps;
}

/* No logo file: the name itself is the logo. Its first letter sits in a ring that draws itself, with a soft glow. */
const Monogram: React.FC<{brand: BrandData; th: Theme; ink: string; u: number}> = ({brand, th, ink, u}) => {
	const letter = Array.from((brand.name || brand.title || '•').trim())[0] || '•';
	const ring = ease(prog(u, 0.15, 1.0));
	const R = 190, C = 2 * Math.PI * R;
	const glow = prog(u, 0.8, 0.8);
	return (
		<div style={{width: '100%', height: '100%', position: 'relative', display: 'flex', alignItems: 'center', justifyContent: 'center'}}>
			<svg width={420} height={420} viewBox="0 0 420 420" style={{position: 'absolute', left: 0, top: 0}}>
				<circle cx={210} cy={210} r={R} fill="none" stroke={th.accent} strokeWidth={6} strokeLinecap="round" strokeDasharray={C} strokeDashoffset={C * (1 - ring)} transform="rotate(-90 210 210)" />
				<circle cx={210} cy={210} r={R + 26} fill="none" stroke={th.accent} strokeOpacity={0.25 * ring} strokeWidth={2} />
			</svg>
			<div style={{...text(th, 220, 900, ink), lineHeight: 1, opacity: ease(prog(u, 0.45, 0.5)), transform: `scale(${0.7 + 0.3 * ease(prog(u, 0.45, 0.6))})`, textShadow: `0 0 ${50 * glow}px ${th.accent}99`}}>{letter}</div>
		</div>
	);
};

/** The logo ending for the styles other than the ring that the kits already draw: slam | orbit | wipe. */
export const LogoEnding: React.FC<{brand: BrandData; th: Theme}> = ({brand, th}) => {
	const t = useCurrentFrameSec(th.fps);
	if ((!brand.logo && !brand.wordmark) || t < brand.at) return null;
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
				{brand.logo ? <Img src={staticFile(brand.logo)} style={{width: '100%', height: '100%', objectFit: 'contain'}} /> : <Monogram brand={brand} th={th} ink={ink} u={u} />}
			</div>
			{brand.name || brand.title ? <div style={{position: 'absolute', left: 0, width: th.W, top: 1190, display: 'flex', flexDirection: 'column', alignItems: 'center', opacity: nameIn, transform: motion === 'wipe' ? `translateX(${(1 - nameIn) * 80}px)` : `translateY(${(1 - nameIn) * 30}px)`}}>
				{brand.name ? <div style={{...text(th, 68, 800, ink), whiteSpace: 'nowrap'}}>{brand.name}</div> : null}
				{brand.title ? <div style={{...text(th, 32, 600, ink), marginTop: 12, opacity: 0.78}}>{brand.title}</div> : null}
			</div> : null}
		</>
	);
};
