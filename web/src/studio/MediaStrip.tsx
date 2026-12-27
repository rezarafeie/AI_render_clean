import React from "react";
import { createPortal } from "react-dom";
import { useAuthenticatedMediaUrl } from "../AuthenticatedMedia";
import { Icon } from "../components/Icon";
import { faNumber } from "../format";

export type StripItem = { src: string; kind: "image" | "video"; label?: string };

/** One thumbnail: a picture, or a clip's first frame with a play mark. Both are downloaded with the person's sign-in (a plain <video src> cannot send it). */
function Thumb({ item }: { item: StripItem }) {
  const url = useAuthenticatedMediaUrl(item.src);
  if (item.kind === "image") return url ? <img src={url} alt={item.label || ""} draggable={false}/> : <span className="ms-wait"/>;
  return <>
    {url ? <video src={`${url}#t=0.1`} muted playsInline preload="metadata" aria-hidden="true"/> : <span className="ms-wait"/>}
    <span className="act-play" aria-hidden="true"><Icon name="play" size={16}/></span>
  </>;
}

function Big({ item }: { item: StripItem }) {
  const url = useAuthenticatedMediaUrl(item.src);
  if (!url) return <span className="spinner"/>;
  return item.kind === "image" ? <img src={url} alt={item.label || ""}/> : <video src={url} controls autoPlay loop playsInline/>;
}

/**
 * Every picture and clip of one message or step: ONE row side by side that scrolls sideways (like the render frames), never wrapping under itself.
 * A click opens it large over a dim scrim; the arrows (or the keyboard) go to the previous / next one, and a clip plays there with sound controls.
 */
export function MediaStrip({ items, label }: { items: StripItem[]; label?: string }) {
  const [open, setOpen] = React.useState<number | null>(null);
  React.useEffect(() => {
    if (open === null) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(null);
      else if (event.key === "ArrowRight") setOpen(i => i === null ? i : Math.min(items.length - 1, i + 1));
      else if (event.key === "ArrowLeft") setOpen(i => i === null ? i : Math.max(0, i - 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, items.length]);
  if (!items.length) return null;
  const current = open !== null ? items[open] : undefined;
  return <>
    <div className="ms-strip" dir="ltr" tabIndex={0} aria-label={label}>
      {items.map((item, index) => <button type="button" key={item.src} className="ms-thumb" data-kind={item.kind}
        onClick={event => { event.stopPropagation(); setOpen(index); }} aria-label={item.label || (item.kind === "video" ? "پخش کلیپ" : "نمایش تصویر")}>
        <Thumb item={item}/>
      </button>)}
    </div>
    {current && open !== null ? createPortal(<div className="overlay" role="dialog" aria-modal="true" aria-label={current.kind === "video" ? "کلیپ" : "تصویر"}
      onMouseDown={event => { if (event.target === event.currentTarget) setOpen(null); }}>
      <figure className="mg-lightbox rc-frame-view ms-view">
        <Big key={current.src} item={current}/>
        <figcaption dir="rtl">{current.label ? `${current.label} · ` : ""}{faNumber(open + 1)} از {faNumber(items.length)}</figcaption>
        <button type="button" className="icon-btn mg-lightbox-close" onClick={() => setOpen(null)} aria-label="بستن"><Icon name="close" size={18}/></button>
        {open > 0 ? <button type="button" className="icon-btn rc-frame-nav" data-side="prev" onClick={() => setOpen(open - 1)} aria-label="قبلی">‹</button> : null}
        {open < items.length - 1 ? <button type="button" className="icon-btn rc-frame-nav" data-side="next" onClick={() => setOpen(open + 1)} aria-label="بعدی">›</button> : null}
      </figure>
    </div>, document.body) : null}
  </>;
}
