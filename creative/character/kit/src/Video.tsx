// A character film: every scene is one clip of the SAME 3D character (a picture of it in a new pose, moved by an image-to-video model), a big Persian word that
// pops on its cue word, and the narration line below with the spoken word lit. Nothing here is written by a model: scenes come from character.json.
import React from 'react';
import {AbsoluteFill, Img, OffthreadVideo, Sequence, continueRender, delayRender, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import timing from './timing.json';
import plan from './character.json';

type Word = {t: string; s: number; e: number};
type Scene = {id: string; start: number; dur: number; end: number; text: string; words: Word[]};
type Item = {id: string; kind: 'clip' | 'still'; file: string; still: string; rate: number; word: string; cue: number; place: 'top' | 'bottom'};
const scenes = (timing as unknown as {scenes: Scene[]}).scenes;
const items = (plan as unknown as {items: Item[]}).items;
const P = (plan as unknown as {palette: {bg: string; accent: string; text: string; shadow: string}}).palette;
const FACES = (plan as unknown as {faces: {file: string; weight: string}[]}).faces;
const clamp = (x: number, a = 0, b = 1) => Math.min(b, Math.max(a, x));

const Fonts: React.FC = () => (
	<style>
		{FACES.map((f) => `@font-face{font-family:'Doran';src:url('${staticFile('fonts/' + f.file)}');font-weight:${f.weight};font-display:block;}`).join('\n')}
	</style>
);

const BigWord: React.FC<{text: string; cue: number; place: 'top' | 'bottom'; dur: number}> = ({text, cue, place, dur}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const t = frame / fps;
	if (!text || t < cue) return null;
	const pop = spring({frame: frame - Math.round(cue * fps), fps, config: {damping: 11, stiffness: 150, mass: 0.7}});
	const out = interpolate(t, [dur - 0.25, dur], [1, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
	const length = Array.from(text.replace(/\s/g, '')).length;
	const size = clamp(330 - length * 16, 130, 270);
	const tilt = -3 + Math.sin(t * 2.2) * 0.8;
	const shadow = `0 10px 0 ${P.shadow}, 0 0 34px ${P.shadow}`;
	return (
		<div style={{position: 'absolute', left: 40, right: 40, [place]: place === 'top' ? 170 : 420, display: 'flex', justifyContent: 'center', direction: 'rtl', opacity: out,
			transform: `scale(${0.4 + pop * 0.6}) rotate(${tilt}deg)`}}>
			<div style={{fontFamily: 'Doran', fontWeight: 900, fontSize: size, lineHeight: 1.05, textAlign: 'center', color: P.accent, textShadow: shadow, WebkitTextStroke: `10px ${P.shadow}`, paintOrder: 'stroke fill'}}>
				{text}
			</div>
		</div>
	);
};

const Caption: React.FC<{scene: Scene}> = ({scene}) => {
	const frame = useCurrentFrame();
	const t = frame / useVideoConfig().fps;
	return (
		<div style={{position: 'absolute', left: 60, right: 60, bottom: 250, direction: 'rtl', textAlign: 'center', fontFamily: 'Doran', fontWeight: 700, fontSize: 58, lineHeight: 1.55}}>
			<span style={{background: 'rgba(0,0,0,0.42)', padding: '10px 26px', borderRadius: 26, boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone'}}>
				{scene.words.map((w, i) => {
					const on = t >= w.s;
					const now = t >= w.s && t < w.e;
					return <span key={i} style={{color: now ? P.accent : on ? P.text : 'rgba(255,255,255,0.55)'}}>{w.t}{' '}</span>;
				})}
			</span>
		</div>
	);
};

const SceneView: React.FC<{scene: Scene; item: Item; index: number; length: number}> = ({scene, item, index, length}) => {   // frame 0 = the scene's start
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const t = frame / fps;
	const dur = length / fps;
	const fade = index === 0 ? 1 : clamp(t / 0.22);
	const push = 1 + 0.04 * (t / Math.max(dur, 1));
	return (
		<AbsoluteFill style={{background: P.bg, opacity: fade}}>
			<AbsoluteFill style={{transform: `scale(${push})`}}>
				<Img src={staticFile('media/' + item.still)} style={{width: '100%', height: '100%', objectFit: 'cover'}} />
				{item.kind === 'clip' ? <OffthreadVideo src={staticFile('media/' + item.file)} muted playbackRate={item.rate} style={{width: '100%', height: '100%', objectFit: 'cover'}} /> : null}
			</AbsoluteFill>
			<BigWord text={item.word} cue={item.cue} place={item.place} dur={dur} />
			<Caption scene={scene} />
		</AbsoluteFill>
	);
};

export const Main: React.FC = () => {
	const [handle] = React.useState(() => delayRender('fonts'));
	React.useEffect(() => {
		Promise.all([900, 700].map((w) => document.fonts.load(`${w} 60px Doran`, 'سلام'))).catch(() => null).then(() => document.fonts.ready).then(() => continueRender(handle));
	}, [handle]);
	const {fps} = useVideoConfig();
	return (
		<AbsoluteFill style={{background: P.bg}}>
			<Fonts />
			{scenes.map((scene, i) => {
				const item = items.find((x) => x.id === scene.id);
				if (!item) return null;
				const from = i === 0 ? 0 : Math.round(scene.start * fps);          // the first scene also covers the lead-in, so there is never an empty frame
				const lead = i === 0 ? Math.round(scene.start * fps) : 0;
				const end = i + 1 < scenes.length ? Math.round(scenes[i + 1].start * fps) : Math.round(timing.total * fps);
				const length = Math.max(1, end - from);
				return (
					<Sequence key={scene.id} from={from} durationInFrames={length}>
						<Sequence from={lead}><SceneView scene={scene} item={item} index={i} length={length - lead} /></Sequence>
					</Sequence>
				);
			})}
		</AbsoluteFill>
	);
};
