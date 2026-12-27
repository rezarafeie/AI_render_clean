import React from 'react';
import {interpolate, spring, useCurrentFrame, useVideoConfig, Easing, Img, OffthreadVideo, Loop, staticFile} from 'remotion';

import {THEME} from './theme';

/* Design tokens of THIS film (written per film into theme.ts from its direction; never hard-coded here). */
export const G = THEME.accent;          // main accent (highlighted words, badges, charts)
export const GL = THEME.accentLight;    // accent on dark pills, light, glow
export const GD = THEME.accentDark;     // deep accent
export const INK = THEME.ink;           // main text
export const MUTED = THEME.muted;       // secondary text
export const PILL_BG = THEME.pillBg;    // pill background (CSS)
export const PILL_INK = THEME.pillInk;  // pill text
export const FONT = THEME.font;         // the film's font family

export const clamp = (x: number) => Math.max(0, Math.min(1, x));
export const easeOut = Easing.bezier(0.16, 1, 0.3, 1);
export const easeInOut = Easing.bezier(0.65, 0, 0.35, 1);

export const useT = () => {
	const f = useCurrentFrame();
	const {fps} = useVideoConfig();
	return f / fps;
};

/** progress 0..1 starting at `at` seconds, eased */
export const prog = (t: number, at: number, dur = 0.5, ease = easeOut) =>
	ease(clamp((t - at) / dur));

export const useSpr = (at: number, damping = 13, mass = 0.8) => {
	const f = useCurrentFrame();
	const {fps} = useVideoConfig();
	return spring({frame: f - at * fps, fps, config: {damping, mass, stiffness: 120}});
};

type Cue = (s: string, occ?: number, offset?: number) => number;
export const SceneCtx = React.createContext<{dur: number; cue: Cue}>({dur: 1, cue: () => 0});
export const useScene = () => React.useContext(SceneCtx);

/** Text that rises in with blur */
export const Txt: React.FC<{
	at: number;
	size?: number;
	weight?: number;
	color?: string;
	style?: React.CSSProperties;
	children: React.ReactNode;
	from?: 'up' | 'down' | 'scale';
	dur?: number;
}> = ({at, size = 52, weight = 500, color = INK, style, children, from = 'up', dur = 0.55}) => {
	const t = useT();
	const p = prog(t, at, dur);
	const s = useSpr(at, 12, 0.7);
	const tr =
		from === 'scale'
			? `scale(${interpolate(s, [0, 1], [0.6, 1])})`
			: `translateY(${(1 - p) * (from === 'up' ? 40 : -40)}px)`;
	return (
		<div
			style={{
				fontFamily: FONT,
				fontSize: size,
				fontWeight: weight,
				color,
				direction: 'rtl',
				lineHeight: 1.25,
				opacity: p,
				filter: p < 1 ? `blur(${(1 - p) * 12}px)` : undefined, // no filter once settled: a permanent filter is costly in software rendering
				transform: tr,
				whiteSpace: 'nowrap',
				...style,
			}}
		>
			{children}
		</div>
	);
};

/** Big headline that reveals word by word */
export const Words: React.FC<{
	text: string;
	at: number;
	size?: number;
	weight?: number;
	color?: string;
	stagger?: number;
	style?: React.CSSProperties;
	hl?: string[];
}> = ({text, at, size = 150, weight = 900, color = INK, stagger = 0.12, style, hl = []}) => {
	const t = useT();
	const words = text.split(' ');
	return (
		<div
			style={{
				fontFamily: FONT,
				fontSize: size,
				fontWeight: weight,
				color,
				direction: 'rtl',
				lineHeight: 1.12,
				letterSpacing: 0, // Persian: any letter-spacing breaks the joining
				display: 'flex',
				flexWrap: 'nowrap',
				whiteSpace: 'nowrap',
				justifyContent: 'center',
				gap: `0 ${size * 0.22}px`,
				...style,
			}}
		>
			{words.map((w, i) => {
				const p = prog(t, at + i * stagger, 0.6);
				return (
					<span
						key={i}
						style={{
							display: 'inline-block',
							opacity: p,
							transform: `translateY(${(1 - p) * 60}px) scale(${0.85 + 0.15 * p})`,
							filter: p < 1 ? `blur(${(1 - p) * 14}px)` : undefined,
							color: hl.includes(w) ? G : color,
						}}
					>
						{w}
					</span>
				);
			})}
		</div>
	);
};

/** Dark pill with optional green highlighted part */
export const Pill: React.FC<{at: number; children: React.ReactNode; style?: React.CSSProperties; size?: number; light?: boolean}> = ({
	at,
	children,
	style,
	size = 40,
	light,
}) => {
	const s = useSpr(at, 14, 0.6);
	const t = useT();
	const p = prog(t, at, 0.35);
	return (
		<div
			style={{
				fontFamily: FONT,
				fontWeight: 700,
				fontSize: size,
				direction: 'rtl',
				color: light ? INK : PILL_INK,
				background: light ? 'rgba(255,255,255,0.85)' : PILL_BG,
				border: light ? '2px solid rgba(0,0,0,0.08)' : 'none',
				padding: `${size * 0.32}px ${size * 0.6}px`,
				borderRadius: size * 0.35,
				boxShadow: '0 18px 40px rgba(0,0,0,0.22), inset 0 1px 0 rgba(255,255,255,0.12)',
				whiteSpace: 'nowrap',
				opacity: p,
				transform: `scale(${interpolate(s, [0, 1], [0.5, 1])})`,
				...style,
			}}
		>
			{children}
		</div>
	);
};

export const Hl: React.FC<{children: React.ReactNode}> = ({children}) => <span style={{color: GL}}>{children}</span>;

export const Badge: React.FC<{label: string; at: number; style?: React.CSSProperties; dim?: boolean; active?: boolean; strike?: boolean}> = ({
	label,
	at,
	style,
	dim,
	active,
	strike,
}) => {
	const s = useSpr(at, 12, 0.6);
	return (
		<div
			style={{
				fontFamily: FONT,
				fontWeight: 800,
				fontSize: 40,
				direction: 'rtl',
				color: active ? '#fff' : G,
				background: active ? G : 'rgba(255,255,255,0.55)',
				border: `3px solid ${G}`,
				padding: '8px 34px 12px',
				borderRadius: 100,
				whiteSpace: 'nowrap',
				opacity: s * (dim ? 0.35 : 1),
				transform: `scale(${interpolate(s, [0, 1], [0.4, 1])})`,
				textDecoration: strike ? 'line-through' : 'none',
				boxShadow: active ? '0 12px 30px rgba(0,0,0,0.25)' : 'none',
				...style,
			}}
		>
			{label}
		</div>
	);
};

export const Abs: React.FC<{x?: number; y: number; children: React.ReactNode; style?: React.CSSProperties; anchor?: 'center' | 'right' | 'left'}> = ({
	x = 540,
	y,
	children,
	style,
	anchor = 'center',
}) => (
	<div
		style={{
			position: 'absolute',
			left: x,
			top: y,
			transform: anchor === 'center' ? 'translate(-50%,-50%)' : anchor === 'right' ? 'translate(-100%,-50%)' : 'translate(0,-50%)',
			display: 'flex',
			flexDirection: 'column',
			alignItems: anchor === 'center' ? 'center' : anchor === 'right' ? 'flex-end' : 'flex-start',
			...style,
		}}
	>
		{children}
	</div>
);

/** Floating idle motion */
export const useFloat = (amp = 10, speed = 1, phase = 0) => {
	const t = useT();
	return Math.sin(t * speed * 2 + phase) * amp;
};

/** pops an svg/html element in with spring scale */
export const Pop: React.FC<{at: number; children: React.ReactNode; style?: React.CSSProperties; from?: number; origin?: string; damping?: number}> = ({
	at,
	children,
	style,
	from = 0.3,
	origin = '50% 50%',
	damping = 12,
}) => {
	const s = useSpr(at, damping, 0.9);
	const t = useT();
	return (
		<div
			style={{
				transform: `scale(${interpolate(s, [0, 1], [from, 1])})`,
				transformOrigin: origin,
				opacity: prog(t, at, 0.3),
				...style,
			}}
		>
			{children}
		</div>
	);
};

export const fa = (n: number | string) => String(n).replace(/[0-9]/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[+d]);


/* A moving clip from public/photos (clipN.mp4, muted, loops while the scene lasts). Same box, entrance and framing props as <Photo>; use it for the character's
   acting. `rate` slows or speeds the clip (a 5 s clip under a 7 s scene: rate 0.75). */
/* A film picture/clip path as written by any author: "photos/clip4.mp4", "clip4.mp4", "/photos/photos/clip4.mp4" all mean public/photos/clip4.mp4
   (film df3ad0d49e23: the art library added "photos/" to a path the scene had already prefixed, and every scene failed with a 404). */
const media = (src: string) => {
  const name = String(src || '').match(/(?:^|\/)((?:photo|clip)\d+\.(?:jpe?g|png|webp|mp4|webm))$/i);
  return staticFile(name ? 'photos/' + name[1] : String(src || '').replace(/^\/+/, ''));
};

export const Clip: React.FC<{
  src: string; x?: number; y?: number; w: number; h: number; at?: number; radius?: number; fit?: 'cover' | 'contain'; rate?: number;
  shadow?: boolean; style?: React.CSSProperties; focus?: string; cutout?: boolean;
}> = ({src, x = 540, y = 960, w, h, at = 0, radius = 36, fit = 'cover', rate = 1, shadow = true, style, focus = '50% 50%', cutout}) => {
  const t = useT();
  const {fps} = useVideoConfig();
  const enter = prog(t, at, 0.7);
  const span = Math.round(5 * fps);           // the clips are 5 s: played again from the start in a longer scene (OffthreadVideo has no loop prop)
  // `cutout`: the character clip is shot on the film's own flat ground colour (= the backdrop), so it is drawn bare: no frame, no box shadow, nothing
  // cropped, its edges faded into the backdrop so no seam shows
  const bare = cutout ?? /\.webm$/i.test(src);
  const alpha = /\.webm$/i.test(src);
  if (bare) {
    return (
      <div style={{position: 'absolute', ...characterBox(x, y, w, h), opacity: enter, transformOrigin: '50% 100%',
        transform: `translateY(${(1 - enter) * 40}px) scale(${0.96 + 0.04 * enter})`, ...(alpha ? {} : SOFT_EDGE), ...style}}>
        <Loop durationInFrames={span}><OffthreadVideo src={media(src)} muted transparent={alpha} playbackRate={rate}
          style={{width: '100%', height: '100%', objectFit: 'contain', objectPosition: '50% 100%'}} /></Loop>
      </div>
    );
  }
  return (
    <div style={{position: 'absolute', left: x - w / 2, top: y - h / 2, width: w, height: h, borderRadius: radius, overflow: 'hidden', opacity: enter,
      transform: `scale(${0.94 + 0.06 * enter})`, boxShadow: shadow ? '0 30px 80px rgba(0,0,0,0.35)' : 'none', ...style}}>
      <Loop durationInFrames={span}><OffthreadVideo src={media(src)} muted playbackRate={rate} style={{width: '100%', height: '100%', objectFit: fit, objectPosition: focus}} /></Loop>
    </div>
  );
};

/* The film's character is the star: drawn at least ~57% of the frame height (its pictures are already cut close around it), feet on the box's
   bottom edge, never reaching up into the headline zone (y < 560) nor below the frame. A smaller box given by the scene is grown around its feet. */
const characterBox = (x: number, y: number, w: number, h: number) => {
  const H = Math.min(1300, Math.max(h, 1100));
  const W = Math.max(w, H * 0.75);
  const bottom = Math.min(1860, Math.max(y + h / 2, 560 + H));
  return {left: x - W / 2, top: bottom - H, width: W, height: H};
};

// edges of a picture/clip on the film's own flat ground fade into the backdrop: a tiny colour difference never shows as a seam
const EDGE_X = 'linear-gradient(to right, transparent, rgba(0,0,0,0.35) 4%, rgba(0,0,0,0.8) 8%, #000 12%, #000 88%, rgba(0,0,0,0.8) 92%, rgba(0,0,0,0.35) 96%, transparent)';
const EDGE_Y = 'linear-gradient(to bottom, transparent, rgba(0,0,0,0.3) 5%, rgba(0,0,0,0.75) 10%, #000 15%, #000 88%, rgba(0,0,0,0.75) 93%, rgba(0,0,0,0.3) 97%, transparent)';
const SOFT_EDGE: React.CSSProperties = {
  WebkitMaskImage: `${EDGE_X}, ${EDGE_Y}`, WebkitMaskComposite: 'source-in', maskImage: `${EDGE_X}, ${EDGE_Y}`,
  maskComposite: 'intersect',
} as React.CSSProperties;

/* The film's character (photos/photoN.jpg shot on the film's own flat ground colour, which is also the backdrop): drawn bare, IN the scene, never in a
   frame or card; its edges fade into the backdrop. (x, y) = the centre of its box; the picture fits inside the box (contain) and rests on its bottom edge.
   A light idle bob keeps it alive; `at` = seconds when it enters (rises in), `flip` mirrors it so it can face the other side of the frame. */
export const Cutout: React.FC<{
  src: string; x?: number; y?: number; w: number; h: number; at?: number; flip?: boolean; bob?: number; style?: React.CSSProperties;
}> = ({src, x = 540, y = 1100, w, h, at = 0, flip = false, bob = 6, style}) => {
  const t = useT();
  const enter = prog(t, at, 0.6);
  const float = Math.sin(t * 2.2) * bob;
  return (
    <div style={{position: 'absolute', ...characterBox(x, y, w, h), opacity: enter,
      transform: `translateY(${(1 - enter) * 60 + float}px) scale(${0.92 + 0.08 * enter})`, transformOrigin: '50% 100%', ...SOFT_EDGE, ...style}}>
      <Img src={media(src)} style={{width: '100%', height: '100%', objectFit: 'contain', objectPosition: '50% 100%', transform: flip ? 'scaleX(-1)' : undefined}} />
    </div>
  );
};

/* A real photograph from public/photos (the files named in the brief). Fills its box (cover) or fits inside it (contain), with a slow push-in over the scene and an
   optional rounded frame. `at` = seconds when it enters (fade + scale). Never stretches the picture. */
export const Photo: React.FC<{
  src: string; x?: number; y?: number; w: number; h: number; at?: number; radius?: number; fit?: 'cover' | 'contain';
  zoom?: [number, number]; pan?: [number, number]; shadow?: boolean; style?: React.CSSProperties; focus?: string;
}> = ({src, x = 540, y = 960, w, h, at = 0, radius = 36, fit = 'cover', zoom = [1, 1.08], pan = [0, 0], shadow = true, style, focus = '50% 50%'}) => {
  const {dur} = useScene();
  const t = useT();
  const enter = prog(t, at, 0.7);
  const life = clamp(t / Math.max(0.1, dur));
  const scale = zoom[0] + (zoom[1] - zoom[0]) * life;
  return (
    <div style={{position: 'absolute', left: x - w / 2, top: y - h / 2, width: w, height: h, borderRadius: radius, overflow: 'hidden', opacity: enter,
      transform: `scale(${0.94 + 0.06 * enter})`, boxShadow: shadow ? '0 30px 80px rgba(0,0,0,0.35)' : 'none', ...style}}>
      <Img src={media(src)} style={{width: '100%', height: '100%', objectFit: fit, objectPosition: focus,
        transform: `scale(${scale}) translate(${pan[0] * life}px, ${pan[1] * life}px)`}} />
    </div>
  );
};

/* ---------- Real maps (Natural Earth borders, public domain; src/geo.json) ----------
   Never draw a country's outline by hand: a hand-drawn Iran or Europe is always wrong. <CountryMap name="Iran"/> draws the true border, fitted into its box;
   <RegionMap names={['Iran','Iraq','Turkey']} highlight={['Iran']}/> frames several countries together with their neighbours; <WorldMap highlight={['Iran']}/>.
   Names are the English names (Iran, Iraq, Turkey, Afghanistan, Saudi Arabia, United Arab Emirates, United States of America, United Kingdom, Germany...);
   a few Persian names and short forms work too. pins: [{lon, lat, label?}] puts a dot (a city) at its real place. `at` starts the outline drawing itself. */
import GEO from './geo.json';
type GeoC = {id: string; name: string; d: string; box: [number, number, number, number]};
const GEO_ALIAS: Record<string, string> = {
	'ایران': 'Iran', 'عراق': 'Iraq', 'ترکیه': 'Turkey', 'افغانستان': 'Afghanistan', 'پاکستان': 'Pakistan', 'عربستان': 'Saudi Arabia', 'امارات': 'United Arab Emirates',
	'قطر': 'Qatar', 'کویت': 'Kuwait', 'عمان': 'Oman', 'بحرین': 'Bahrain', 'سوریه': 'Syria', 'لبنان': 'Lebanon', 'اسرائیل': 'Israel', 'مصر': 'Egypt', 'روسیه': 'Russia',
	'چین': 'China', 'هند': 'India', 'ژاپن': 'Japan', 'آمریکا': 'United States of America', 'امریکا': 'United States of America', 'کانادا': 'Canada', 'آلمان': 'Germany',
	'فرانسه': 'France', 'انگلیس': 'United Kingdom', 'بریتانیا': 'United Kingdom', 'ایتالیا': 'Italy', 'اسپانیا': 'Spain', 'آذربایجان': 'Azerbaijan', 'ارمنستان': 'Armenia',
	'ترکمنستان': 'Turkmenistan', 'ازبکستان': 'Uzbekistan', 'تاجیکستان': 'Tajikistan', 'گرجستان': 'Georgia', 'استرالیا': 'Australia', 'برزیل': 'Brazil',
	usa: 'United States of America', us: 'United States of America', 'united states': 'United States of America', america: 'United States of America',
	uk: 'United Kingdom', britain: 'United Kingdom', england: 'United Kingdom', uae: 'United Arab Emirates', emirates: 'United Arab Emirates', turkiye: 'Turkey',
	'south korea': 'South Korea', korea: 'South Korea', 'north korea': 'North Korea', 'czech republic': 'Czechia', persia: 'Iran',
};
const geoFind = (name: string): GeoC | undefined => {
	const all = GEO as unknown as GeoC[];
	const key = GEO_ALIAS[name.trim()] || GEO_ALIAS[name.trim().toLowerCase()] || name.trim();
	return all.find((c) => c.name.toLowerCase() === key.toLowerCase()) || all.find((c) => c.name.toLowerCase().startsWith(key.toLowerCase()));
};
// the plane of geo.json: x = (lon + 180) * 5, y = (90 - lat) * 5
export const geoXY = (lon: number, lat: number): [number, number] => [(lon + 180) * 5, (90 - lat) * 5];

const MapFrame: React.FC<{
	countries: GeoC[]; focus: [number, number, number, number]; highlight?: string[]; x?: number; y?: number; w: number; h: number; at?: number;
	fill?: string; stroke?: string; strokeWidth?: number; dim?: string; pins?: {lon: number; lat: number; label?: string}[]; pad?: number; style?: React.CSSProperties;
}> = ({countries, focus, highlight = [], x = 540, y = 960, w, h, at = 0, fill = G, stroke = INK, strokeWidth = 3, dim = 'rgba(0,0,0,0.10)', pins = [], pad = 0.08, style}) => {
	const t = useT();
	const draw = prog(t, at, 1.1, easeInOut);
	const fillIn = prog(t, at + 0.6, 0.6);
	// a degree of longitude is shorter than a degree of latitude away from the equator: x is squeezed by cos(latitude)
	const midLat = 90 - (focus[1] + focus[3]) / 10;
	const k = Math.max(0.2, Math.cos((midLat * Math.PI) / 180));
	let [x0, y0, x1, y1] = focus;
	const bw = (x1 - x0) * k, bh = y1 - y0;
	const scale = Math.min(w / (bw * (1 + 2 * pad)), h / (bh * (1 + 2 * pad)));
	const vw = w / scale, vh = h / scale;
	const cx = ((x0 + x1) / 2) * k, cy = (y0 + y1) / 2;
	const hl = new Set(highlight.map((n) => geoFind(n)?.name).filter(Boolean) as string[]);
	return (
		<svg width={w} height={h} viewBox={`${cx - vw / 2} ${cy - vh / 2} ${vw} ${vh}`}
			style={{position: 'absolute', left: x - w / 2, top: y - h / 2, overflow: 'hidden', ...style}}>
			<g transform={`scale(${k},1)`}>
				{countries.map((c) => {
					const on = hl.size === 0 || hl.has(c.name);
					return (
						<path key={c.name} d={c.d} pathLength={1} vectorEffect="non-scaling-stroke"
							fill={on ? fill : dim} fillOpacity={on ? fillIn : fillIn * 0.9}
							stroke={stroke} strokeWidth={on ? strokeWidth : Math.max(1, strokeWidth / 2)} strokeOpacity={on ? 1 : 0.35}
							strokeDasharray={1} strokeDashoffset={1 - draw} strokeLinejoin="round" />
					);
				})}
			</g>
			{pins.map((p, i) => {
				const [px, py] = geoXY(p.lon, p.lat);
				const s = prog(t, at + 1.1 + i * 0.15, 0.4);
				const r = 9 / scale;
				return (
					<g key={i} opacity={s}>
						<circle cx={px * k} cy={py} r={r * (0.6 + 0.4 * s)} fill={INK} stroke="#fff" strokeWidth={3 / scale} />
						{p.label ? <text x={px * k} y={py - r * 2} fontSize={42 / scale} fontWeight={800} textAnchor="middle" fill={INK} stroke="#fff" strokeWidth={8 / scale}
							paintOrder="stroke" style={{fontFamily: 'inherit'}}>{p.label}</text> : null}
					</g>
				);
			})}
		</svg>
	);
};

const unionBox = (cs: GeoC[]): [number, number, number, number] =>
	[Math.min(...cs.map((c) => c.box[0])), Math.min(...cs.map((c) => c.box[1])), Math.max(...cs.map((c) => c.box[2])), Math.max(...cs.map((c) => c.box[3]))];
const nearby = (box: [number, number, number, number], margin: number) =>
	(GEO as unknown as GeoC[]).filter((c) => c.box[2] > box[0] - margin && c.box[0] < box[2] + margin && c.box[3] > box[1] - margin && c.box[1] < box[3] + margin);

/** One country's true outline. neighbors: also the countries around it, faded, for context. */
export const CountryMap: React.FC<{name: string; x?: number; y?: number; w: number; h: number; at?: number; fill?: string; stroke?: string; strokeWidth?: number;
	neighbors?: boolean; pins?: {lon: number; lat: number; label?: string}[]; style?: React.CSSProperties}> = ({name, neighbors = false, ...rest}) => {
	const c = geoFind(name);
	if (!c) return null;
	const countries = neighbors ? nearby(c.box, (c.box[2] - c.box[0]) * 0.4) : [c];
	return <MapFrame countries={countries} focus={c.box} highlight={neighbors ? [c.name] : []} pad={neighbors ? 0.02 : 0.06} {...rest} />;
};

/** Several countries framed together (a region); `highlight` picks the ones in the accent, the rest are faded. */
export const RegionMap: React.FC<{names: string[]; highlight?: string[]; x?: number; y?: number; w: number; h: number; at?: number; fill?: string; stroke?: string;
	strokeWidth?: number; pins?: {lon: number; lat: number; label?: string}[]; style?: React.CSSProperties}> = ({names, highlight, ...rest}) => {
	const cs = names.map(geoFind).filter(Boolean) as GeoC[];
	if (!cs.length) return null;
	const box = unionBox(cs);
	return <MapFrame countries={nearby(box, 20)} focus={box} highlight={highlight ?? cs.map((c) => c.name)} pad={0.04} {...rest} />;
};

/** The whole world; `highlight` countries in the accent. */
export const WorldMap: React.FC<{highlight?: string[]; x?: number; y?: number; w: number; h: number; at?: number; fill?: string; stroke?: string; strokeWidth?: number;
	pins?: {lon: number; lat: number; label?: string}[]; style?: React.CSSProperties}> = ({highlight = [], ...rest}) => (
	<MapFrame countries={(GEO as unknown as GeoC[]).filter((c) => c.name !== 'Antarctica')} focus={[0, 60, 1800, 760]} highlight={highlight} strokeWidth={1.5} pad={0.01} {...rest} />
);
