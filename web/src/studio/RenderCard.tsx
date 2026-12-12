import React from "react";
import { PublishToInstagram } from "../direct/DirectPublish";
import { api, StudioProject } from "../api";
import { AuthenticatedMedia } from "../AuthenticatedMedia";
import { Icon } from "../components/Icon";
import { formatDuration } from "../format";
import { Link } from "react-router-dom";
import { friendlyFailure, renderView } from "./model";
import { LiveFrames, RenderProgress } from './RenderProgress';
import { useRenderStatus } from './renderStatus';

function useElapsed(startedAt: number, running: boolean) {
  const [now, setNow] = React.useState(() => Date.now());
  React.useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [running]);
  return startedAt ? Math.max(0, now - startedAt) : 0;
}

/**
 * One inline card per project. It updates in place while rendering
 * (stage, percentage, elapsed time) and becomes the finished player: no new row per percent.
 */
export function RenderCard({ project, sourceUrl, startedAt, compact, onOpenPreview, onEditAgain, retryHref, onOpenEditor }: {
  project: StudioProject; sourceUrl?: string; startedAt: number;
  /** Desktop: the video lives in the Preview tab, so the chat shows only the status card. */
  compact?: boolean;
  onOpenPreview: () => void; onEditAgain: () => void; retryHref?: string; onOpenEditor?: () => void;
}) {
  const view = renderView(project);
  const output = view.output ? `${api.studioOutputUrl(project.id)}?candidate=${Boolean(view.review)}&version=${encodeURIComponent(view.output)}` : undefined;
  const busy = view.phase === "queued" || view.phase === "rendering" || view.phase === "finalizing";
  const elapsed = useElapsed(startedAt, busy);
  // the newest finished file names this card's version (a talking reel's output link carries no file name)
  const files: string[] = (project.state as any)?.output_files || [];
  const newest = Number(String(files[files.length - 1] || "").match(/_v(\d+)\.mp4$|^v(\d+)\.mp4$/)?.slice(1).find(Boolean) || 0);
  const fileVersion = Number(String(view.output || "").match(/talking_reel_v(\d+)\.mp4/)?.[1] || 0) || (project.engine === "talking" && view.phase === "done" ? newest : 0);
  const version = String(view.output || "").match(/\/v(\d+)(?:_preview)?\.mp4(?:$|\?)/)?.[1] || fileVersion || newest || project.current_version;
  const kept: string[] = fileVersion ? ((project.state as any)?.version_frames?.[String(fileVersion)] || []) : [];
  const status = useRenderStatus(project);
  const title = view.review ? "ویدیو آمادهٔ بررسی شماست" : view.phase === "done" ? "Your video is ready" : view.phase === "failed" ? "Rendering didn’t finish" : view.phase === "finalizing" ? "Finalizing your video" : "Rendering your video";

  return <article className="render-card" data-phase={view.phase} data-compact={compact || undefined} aria-label={title}>
    <header className="rc-head">
      <h3>{title}</h3>
      {view.phase === "done" ? <span className="badge" data-tone="success"><i/>Version {version}</span> : busy && elapsed >= 1000 ? <span className="rc-elapsed">{formatDuration(elapsed, true)}</span> : null}
    </header>

    {compact && view.phase !== "failed" ? null : <div className="rc-frame">
      {output ? <AuthenticatedMedia as="video" controls playsInline preload="metadata" src={output} className="rc-video"/> : <>
        {sourceUrl ? <AuthenticatedMedia as="video" muted playsInline preload="metadata" src={sourceUrl} className="rc-backdrop" aria-hidden="true" tabIndex={-1}/> : <div className="rc-backdrop skeleton" aria-hidden="true"/>}
        <div className="rc-overlay">
          {view.phase === "failed" ? <Icon name="alert" size={28}/> : <span className="spinner rc-spinner" aria-hidden="true"/>}
          {view.phase === "failed" ? <><strong>{view.stageLabel}</strong><p dir="auto" className="bidi wrap-safe">{friendlyFailure(view.message)}</p></> : null}
        </div>
      </>}
    </div>}

    {busy && status ? <RenderProgress project={project}/> : null}
    {!busy && kept.length ? <div className="rc-progress" dir="rtl"><LiveFrames projectId={project.id} frames={kept} version={fileVersion}/></div> : null}

    {view.phase === "done" && output ? <div className="rc-actions">
      <button className="btn btn-sm" onClick={() => void api.downloadAuthenticated(output, `${project.title || "video"}.mp4`)}><Icon name="download" size={15}/>Download</button>
      <PublishToInstagram source={{ project_id: project.id }}/>
      <button className="btn btn-sm btn-secondary" onClick={onOpenPreview}><Icon name="eye" size={15}/>Open in Preview</button>
      <button className="btn btn-sm btn-ghost" onClick={onEditAgain}><Icon name="edit" size={15}/>Edit again</button>
    </div> : null}
  </article>;
}

/**
 * A finished version of any engine's video after a newer run started: it stays where it was in the chat, as its own message, with its own file
 * (the n-th of the project's version files) and the frames that version kept (talking reels). It never follows the project's current state.
 */
export function PastRenderCard({ project, version }: { project: StudioProject; version: number }) {
  const files: string[] = (project.state as any)?.output_files || [];
  const file = files[version - 1];
  if (!file) return null;
  const output = `${api.studioOutputUrl(project.id)}?file=${encodeURIComponent(file)}`;
  const number = Number(file.match(/v(\d+)\.mp4$/)?.[1] || version);
  const kept: string[] = (project.state as any)?.version_frames?.[String(number)] || [];
  return <article className="render-card" data-phase="done" aria-label={`نسخهٔ ${number}`}>
    <header className="rc-head">
      <h3>ویدیوی نسخهٔ {number.toLocaleString("fa-IR")}</h3>
      <span className="badge"><i/>نسخهٔ قبلی</span>
    </header>
    <div className="rc-frame"><AuthenticatedMedia as="video" controls playsInline preload="metadata" src={output} className="rc-video"/></div>      {/* not in the Preview tab: shown here on desktop too */}
    {kept.length ? <div className="rc-progress" dir="rtl"><LiveFrames projectId={project.id} frames={kept} version={number}/></div> : null}
    <div className="rc-actions">
      <button className="btn btn-sm" onClick={() => void api.downloadAuthenticated(output, `${project.title || "video"}-v${number}.mp4`)}><Icon name="download" size={15}/>Download</button>
    </div>
  </article>;
}
