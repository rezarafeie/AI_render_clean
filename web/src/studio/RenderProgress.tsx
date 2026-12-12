import React from "react";
import { createPortal } from "react-dom";
import { StudioProject } from "../api";
import { Icon } from "../components/Icon";
import { AuthenticatedMedia } from "../AuthenticatedMedia";
import { faNumber, useRenderStatus } from "./renderStatus";

/**
 * The one render progress block (the chat card, the Preview tab, the Edit tab and the panel all show exactly this): one label, one percentage, one bar,
 * one hint. Everything comes from useRenderStatus, so two places never disagree. The reel's own frames, when the engine has made some, sit under it.
 */
export function RenderProgress({ project }: { project: StudioProject; hideLabel?: string }) {
  const status = useRenderStatus(project);
  if (!status) return null;
  const frames: string[] = project.state?.live_frames || [];
  const percent = status.percent;
  return <div className="rc-progress" role="status" dir="rtl" data-tone={status.tone}>
    <div className="rc-line"><span className="rc-label">{status.label}</span>{typeof percent === "number" ? <bdi className="rc-percent" dir="ltr">{faNumber(percent)}٪</bdi> : null}</div>
    <div className="meter" data-indeterminate={typeof percent === "number" ? undefined : ""} style={{ ["--value" as string]: `${percent ?? 0}%` }}
      role="progressbar" aria-label="Render progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={typeof percent === "number" ? percent : undefined}/>
    {status.hint ? <p className="rc-hint" data-tone={status.tone}>{status.hint}</p> : null}
    {frames.length > 0 ? <LiveFrames projectId={project.id} frames={frames}/> : null}
  </div>;
}

/** Every frame the engine has made, in time order, in a strip that scrolls sideways (kept at the newest end while it grows); a click opens the
 * frame large, with the previous / next frame on the arrows or the keyboard. */
export function LiveFrames({ projectId, frames, version }: { projectId: string; frames: string[]; version?: number }) {
  const strip = React.useRef<HTMLDivElement>(null);
  const [open, setOpen] = React.useState<number | null>(null);
  const atEnd = React.useRef(true);
  React.useEffect(() => {
    const element = strip.current;
    if (element && atEnd.current) element.scrollLeft = element.scrollWidth;
  }, [frames.length]);
  React.useEffect(() => {
    if (open === null) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(null);
      else if (event.key === "ArrowRight") setOpen(i => i === null ? i : Math.min(frames.length - 1, i + 1));
      else if (event.key === "ArrowLeft") setOpen(i => i === null ? i : Math.max(0, i - 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, frames.length]);
  const url = (name: string) => `/api/studio/projects/${projectId}/live-frames/${name}${version ? `?version=${version}` : ""}`;
  const second = (name: string) => Math.round(Number(name.slice(2, -4)) || 0);
  return <>
    <div className="rc-frames" dir="ltr" ref={strip} aria-label={`فریم‌های ساخته‌شده از ریلز (${faNumber(frames.length)})`}
      onScroll={event => { const e = event.currentTarget; atEnd.current = e.scrollLeft + e.clientWidth >= e.scrollWidth - 8; }}>
      {frames.map((name, index) => <button type="button" key={name} className="rc-frame-btn" onClick={() => setOpen(index)} aria-label={`فریم ثانیهٔ ${faNumber(second(name))}`}>
        <AuthenticatedMedia as="img" src={url(name)} alt="" loading="lazy"/></button>)}
    </div>
    {open !== null && frames[open] ? createPortal(<div className="overlay" role="dialog" aria-modal="true" aria-label="فریم ریلز"
      onMouseDown={event => { if (event.target === event.currentTarget) setOpen(null); }}>
      <figure className="mg-lightbox rc-frame-view">
        <AuthenticatedMedia as="img" src={url(frames[open])} alt={`فریم ثانیهٔ ${faNumber(second(frames[open]))}`}/>
        <figcaption dir="rtl">ثانیهٔ {faNumber(second(frames[open]))} · {faNumber(open + 1)} از {faNumber(frames.length)}</figcaption>
        <button type="button" className="icon-btn mg-lightbox-close" onClick={() => setOpen(null)} aria-label="بستن"><Icon name="close" size={18}/></button>
        {open > 0 ? <button type="button" className="icon-btn rc-frame-nav" data-side="prev" onClick={() => setOpen(open - 1)} aria-label="فریم قبلی">‹</button> : null}
        {open < frames.length - 1 ? <button type="button" className="icon-btn rc-frame-nav" data-side="next" onClick={() => setOpen(open + 1)} aria-label="فریم بعدی">›</button> : null}
      </figure>
    </div>, document.body) : null}
  </>;
}
