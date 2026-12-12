import React from "react";
import AudioPlayer from "./AudioPlayer";
import { api, authFetch, StudioConversation, StudioEvent, StudioProject } from "../api";
import { AuthenticatedMedia, useAuthenticatedMediaUrl } from "../AuthenticatedMedia";
import { Icon } from "../components/Icon";
import { ActivityBlock, ThinkingRow } from "./Activity";
import { PastRenderCard, RenderCard } from "./RenderCard";
import { ProJobCard } from "./ProJobCard";
import { DiscoveryPanel } from "./Discovery";
import { MotionGraphicCard } from "./MotionGraphic";
import { RichText } from "./RichText";
import { TimelineItem } from "./model";
import { ImagePreview } from "./ImagePreview";
import { useFa } from "./locale";
import { messageClock } from "../format";

export interface LocalFileInfo { name: string; type: string; url: string }

/** Lazy preview for an attachment we only know by id: nothing downloads until asked. Its kind comes from a HEAD request (no body), and a video
 * streams by ranges through the read-only media cookie (StreamingVideo): a 170 MB render on a phone shows its first frame at once instead of
 * waiting for the whole file to download into memory (which never finished on mobile). Pictures and audio are small and keep the blob path. */
function RemoteAttachment({ conversationId, id, index, autoOpen, frame }: { conversationId: string; id: string; index: number; autoOpen?: boolean; frame?: boolean }) {
  const [open, setOpen] = React.useState(Boolean(autoOpen));
  const raw = api.studioAttachmentUrl(conversationId, id);
  const [kind, setKind] = React.useState<"image" | "video" | "audio" | "">("");
  React.useEffect(() => {
    if (!open) return;
    let active = true;
    void authFetch(raw, { method: "HEAD" }).then(r => { const type = r.headers.get("content-type") || "";
      if (active) setKind(type.startsWith("image/") ? "image" : type.startsWith("audio/") ? "audio" : "video"); }).catch(() => active && setKind("video"));
    return () => { active = false; };
  }, [open, raw]);
  const url = useAuthenticatedMediaUrl(open && kind && kind !== "video" ? raw : undefined);
  if (!open) return <button className="attach-chip attach-button" onClick={() => setOpen(true)}><span className="attach-icon"><Icon name="paperclip" size={16}/></span><span className="attach-meta"><b>Attachment {index + 1}</b><small>Tap to preview</small></span></button>;
  if (kind === "video") return <div className="attach-preview"><AuthenticatedMedia as="video" src={raw} controls/></div>;
  if (!url || !kind) return <div className="attach-chip"><span className="spinner"/><span className="attach-meta"><small>Loading preview…</small></span></div>;
  return <div className="attach-preview">{kind === "image" ? <ImagePreview src={url} alt={`Attachment ${index + 1}`} frame={frame}/> : <AudioPlayer src={url} authenticated={false} title="صدا"/>}</div>;
}

function Attachments({ conversationId, ids, local, autoOpen, frame }: { conversationId?: string; ids: string[]; local?: LocalFileInfo[]; autoOpen?: boolean;
  /** Pictures a Pro agent showed: their own proportions, opened like the render frames. */ frame?: boolean }) {
  if (local?.length) return <div className="msg-files">{local.map((file, index) => file.type.startsWith("image/")
    ? <div className="attach-preview" key={index}><ImagePreview src={file.url} alt={file.name}/></div>
    : <div className="attach-chip" key={index}><span className="attach-icon"><Icon name={file.type.startsWith("video/") ? "video" : "music"} size={16}/></span><span className="attach-meta"><b className="wrap-safe">{file.name}</b></span></div>)}</div>;
  if (!ids.length || !conversationId) return null;
  return <div className={`msg-files${frame ? " msg-gallery-fit" : ids.length > 2 ? " msg-gallery" : ""}`}>{ids.map((id, index) => <RemoteAttachment key={id} conversationId={conversationId} id={id} index={index} autoOpen={autoOpen} frame={frame}/>)}</div>;
}

/** Time and a copy button under a message: shown on hover (mouse) or when the message is tapped (touch). */
function MessageMeta({ text, at }: { text: string; at: number }) {
  const fa = useFa();
  const [copied, setCopied] = React.useState(false);
  const copy = async (event: React.MouseEvent) => {
    event.stopPropagation();
    try { await navigator.clipboard.writeText(text); }
    catch { const area = document.createElement("textarea"); area.value = text; document.body.appendChild(area); area.select(); try { document.execCommand("copy"); } catch { /* clipboard unavailable */ } area.remove(); }
    setCopied(true); window.setTimeout(() => setCopied(false), 1500);
  };
  return <div className="msg-meta">
    {Number.isFinite(at) && at > 0 ? <time dateTime={new Date(at).toISOString()}>{messageClock(at, fa)}</time> : null}
    {text ? <button type="button" className="msg-copy" onClick={copy} aria-label={copied ? (fa ? "کپی شد" : "Copied") : (fa ? "کپی پیام" : "Copy message")}><Icon name={copied ? "check" : "copy"} size={14}/><span>{copied ? (fa ? "کپی شد" : "Copied") : (fa ? "کپی" : "Copy")}</span></button> : null}
  </div>;
}

function MessageRow({ item, conversationId, localFiles, linkTitles, onRetryMessage }: { item: Extract<TimelineItem, { kind: "message" }>; conversationId?: string; localFiles?: LocalFileInfo[]; linkTitles: Record<string, string>; onRetryMessage: () => void }) {
  const [tapped, setTapped] = React.useState(false);
  const toggle = (event: React.MouseEvent) => { if ((event.target as HTMLElement).closest("a,button,summary,input,textarea,video,audio")) return; if (window.getSelection()?.toString()) return; setTapped(value => !value); };
  return <li className={`msg msg-${item.role}`} data-pending={item.pending || undefined} data-meta={tapped || undefined} onClick={toggle}>
    {item.role === "user"
      ? <>
          <div className="bubble">
            <Attachments conversationId={conversationId} ids={item.attachments} local={item.pending || item.failed ? localFiles : undefined}/>
            {item.content ? <RichText text={item.content} linkTitles={linkTitles}/> : null}
            {item.failed ? <div className="msg-failed"><Icon name="alert" size={14}/>Not sent <button className="link-btn" onClick={onRetryMessage}>Retry</button></div> : null}
          </div>
          {!item.pending && !item.failed ? <MessageMeta text={item.content} at={item.createdAt}/> : null}
        </>
      : <div className="assistant"><span className="assistant-mark" aria-hidden="true"><Icon name="spark" size={13}/></span><div className="assistant-body"><RichText text={item.content} linkTitles={linkTitles}/><Attachments conversationId={conversationId} ids={item.attachments} autoOpen frame={item.pro}/><MessageMeta text={item.content} at={item.createdAt}/></div></div>}
  </li>;
}

export function Thread({ items, conversation, projects, localFiles, thinking, compactRender, retryHref, onOpenEditor, onOpenPreview, onEditAgain, onChoice, onRetryMessage, sourceUrl, linkTitles = {}, events = [] }: {
  items: TimelineItem[]; conversation: StudioConversation | null; projects: StudioProject[]; localFiles?: LocalFileInfo[];
  thinking?: string; compactRender?: boolean; retryHref?: string; onOpenEditor?: (projectId: string) => void; onOpenPreview: (projectId: string) => void; onEditAgain: (projectId: string) => void;
  onChoice: (choice: string) => void; onRetryMessage: () => void; sourceUrl?: string; linkTitles?: Record<string, string>; events?: StudioEvent[];
}) {
  const lastMotion = [...items].reverse().find(item => item.kind === "motion");
  return <ol className="thread" aria-label="Conversation">
    {items.map(item => {
      if (item.kind === "message") return <MessageRow key={item.id} item={item} conversationId={conversation?.id} localFiles={localFiles} linkTitles={linkTitles} onRetryMessage={onRetryMessage}/>;
      if (item.kind === "motion") return <li key={item.id} className="thread-aux"><MotionGraphicCard motionId={item.motionId} events={events} version={item.version} latest={item === lastMotion} summaries={item.summaries} compact={compactRender} onOpenPreview={() => onOpenPreview("")} onEditAgain={() => onEditAgain("")}/></li>;
      if (item.kind === "discovery") return <li key={item.id} className="thread-aux thread-wide"><DiscoveryPanel analysisId={item.analysisId} events={events}/></li>;
      if (item.kind === "activity") return <li key={item.id} className="thread-aux"><ActivityBlock steps={item.steps} live={item.live} retryHref={retryHref} onOpenEditor={onOpenEditor && projects.length ? () => onOpenEditor(projects[projects.length - 1].id) : undefined}/></li>;
      if (item.kind === "render") {
        const project = projects.find(p => p.id === item.projectId);
        if (project && item.version) return <li key={item.id} className="thread-aux"><PastRenderCard project={project} version={item.version}/></li>;
        return project ? <li key={item.id} className="thread-aux"><RenderCard project={project} sourceUrl={sourceUrl} startedAt={item.startedAt} compact={compactRender} onOpenPreview={() => onOpenPreview(project.id)} onEditAgain={() => onEditAgain(project.id)} retryHref={retryHref} onOpenEditor={onOpenEditor ? () => onOpenEditor(project.id) : undefined}/></li> : null;
      }
      if (item.kind === "pro_job") return <li key={item.id} className="thread-aux"><ProJobCard data={item.data} startedAt={item.startedAt} conversationId={conversation?.id} sourceUrl={sourceUrl}/></li>;
      if (item.kind === "question") return item.choices.length && !item.style ? <li key={item.id} className="thread-aux"><div className="choices" role="group" aria-label={item.question || "Quick replies"}>{item.choices.map(choice => <button key={choice.value} className="chip" onClick={() => onChoice(choice.value)}>{choice.label}</button>)}</div></li> : null;
      return null;
    })}
    {thinking ? <li className="thread-aux"><ThinkingRow label={thinking}/></li> : null}
  </ol>;
}
