import React from "react";
import { useNavigate } from "react-router-dom";
import { api, DirectJob, DirectSource, DirectStatus, DirectSuggestion } from "../api";
import { Icon } from "../components/Icon";
import { Sheet } from "../components/Sheet";

/* DirectGPT (direct.rafiei.co): the account link in Settings, the OAuth return page, and «انتشار در اینستاگرام» on finished videos.
   Every call goes through EditorGPT's server; the browser never sees a DirectGPT key or token. */

const RETURN_KEY = "editorgpt.direct.publish";       // the video the person wanted to publish before being sent to connect
const clean = (error: unknown) => String(error instanceof Error ? error.message : error || "").replace(/^\d{3}\s*/, "") || "انجام نشد؛ دوباره امتحان کنید.";
const fa = (n: number | string) => String(n).replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[+d]);

export function DirectLogo({ size = 22 }: { size?: number }) {
  return <svg viewBox="0 0 512 512" width={size} height={size} aria-hidden="true" style={{ borderRadius: size * 0.22, flex: "none" }}>
    <rect width="512" height="512" fill="#0d0d0d"/>
    <g transform="translate(256 256) scale(.78) translate(-255 -263)">
      <path d="M112 250 L398 128 L326 398 L262 302 Z" fill="#fff"/>
      <path d="M262 302 L398 128" stroke="#0d0d0d" strokeWidth="20" strokeLinecap="round" fill="none"/>
    </g>
  </svg>;
}

async function connect(returnTo: string) {
  const { url } = await api.directStart(returnTo);
  window.location.assign(url);
}

/** Settings › سرویس‌های متصل: connect / show / disconnect DirectGPT. */
export function DirectConnectCard() {
  const [status, setStatus] = React.useState<DirectStatus | null>(null);
  const [busy, setBusy] = React.useState("");
  const [error, setError] = React.useState("");
  const [confirm, setConfirm] = React.useState(false);
  const load = React.useCallback(() => api.directStatus().then(setStatus).catch(e => setError(clean(e))), []);
  React.useEffect(() => { void load(); }, [load]);
  if (!status) return null;
  if (!status.configured) return null;
  const pages = status.pages || [];
  return <article className="conn-card" data-connected={status.connected}>
    <header><div style={{ display: "flex", alignItems: "center", gap: 8 }}><DirectLogo/><b>دایرکت جی‌پی‌تی</b>
      {status.connected ? <span className="badge" data-tone="success">متصل</span> : status.revoked ? <span className="badge" data-tone="warning">نیاز به اتصال دوباره</span> : <span className="badge">متصل نیست</span>}</div>
      {status.connected
        ? <p>وصل به: <b>{status.workspace?.name || "فضای کاری"}</b> · {pages.length ? `${fa(pages.length)} پیج اینستاگرام` : "هنوز پیجی در دایرکت وصل نشده"}</p>
        : <p>ویدیوهایت را مستقیم روی پیج اینستاگرام منتشر کن و کامنت و دایرکت هوشمند بساز.</p>}
      {status.connected && pages.length ? <p className="conn-account">{pages.map(p => <bdi key={p.id} dir="ltr" style={{ marginInlineEnd: 8 }}>@{p.username || p.name}</bdi>)}</p> : null}
      {status.warning ? <p className="set-hint">{status.warning}</p> : null}
    </header>
    {error ? <p role="alert">{error}</p> : null}
    <div className="conn-actions">
      {status.connected
        ? <button className="btn btn-sm btn-danger" type="button" disabled={!!busy} onClick={() => setConfirm(true)}>{busy === "unlink" ? "در حال قطع…" : "قطع اتصال"}</button>
        : <button className="btn btn-sm btn-primary" type="button" disabled={!!busy} style={{ background: "#0d0d0d", color: "#fff" }}
            onClick={async () => { setBusy("connect"); setError(""); try { await connect("/settings#integrations"); } catch (e) { setError(clean(e)); setBusy(""); } }}>
            {busy === "connect" ? "در حال باز کردن…" : status.revoked ? "اتصال دوباره" : "اتصال به دایرکت جی‌پی‌تی"}</button>}
    </div>
    {confirm ? <div className="conn-confirm" role="alertdialog" aria-label="قطع اتصال دایرکت جی‌پی‌تی">
      <p>اتصال ادیتور به دایرکت جی‌پی‌تی قطع شود؟ پست‌ها و دایرکت‌های هوشمندِ ساخته‌شده در دایرکت سر جایشان می‌مانند.</p>
      <div className="set-actions"><button className="btn btn-sm btn-danger" type="button" onClick={async () => {
        setConfirm(false); setBusy("unlink"); setError("");
        try { await api.directUnlink(); await load(); } catch (e) { setError(clean(e)); } finally { setBusy(""); }
      }}>بله، قطع شود</button><button className="btn btn-sm btn-secondary" type="button" onClick={() => setConfirm(false)}>انصراف</button></div></div> : null}
  </article>;
}

/** /integrations/direct/callback: DirectGPT sends the person back here with ?code&state (or ?error); the server exchanges the code. */
export function DirectCallback() {
  const navigate = useNavigate();
  const [message, setMessage] = React.useState("در حال اتصال به دایرکت جی‌پی‌تی…");
  const [failed, setFailed] = React.useState(false);
  const once = React.useRef(false);
  React.useEffect(() => {
    if (once.current) return;
    once.current = true;
    const q = new URLSearchParams(window.location.search);
    api.directComplete({ code: q.get("code") || "", state: q.get("state") || "", error: q.get("error") || "" }).then(result => {
      if (!result.connected) { setFailed(true); setMessage(result.message || "اتصال لغو شد."); window.setTimeout(() => navigate(result.return_to || "/settings", { replace: true }), 1800); return; }
      setMessage(`وصل شد: ${result.workspace?.name || "دایرکت جی‌پی‌تی"}`);
      window.setTimeout(() => navigate(result.return_to || "/settings", { replace: true }), 900);
    }).catch(e => { setFailed(true); setMessage(clean(e)); });
  }, [navigate]);
  return <section className="page" dir="rtl" style={{ display: "grid", placeItems: "center", minHeight: "60vh", gap: 16, textAlign: "center" }}>
    <div style={{ display: "grid", gap: 12, justifyItems: "center" }}><DirectLogo size={48}/><p role="status">{message}</p>
      {failed ? <button className="btn btn-secondary" type="button" onClick={() => navigate("/settings#integrations", { replace: true })}>بازگشت به تنظیمات</button> : null}</div>
  </section>;
}

type Mode = "choose" | "quick";
type Button = "none" | "link" | "flow";
type Goal = "content" | "lead" | "api" | "consult" | "agent";
const GOALS: { id: Goal; text: string }[] = [
  { id: "content", text: "ارسال محتوا" }, { id: "lead", text: "جذب لید" }, { id: "consult", text: "مشاوره و فروش" },
  { id: "api", text: "ثبت در سیستم (API)" }, { id: "agent", text: "دستیار هوشمند" },
];

/** The address form of an output (the Telegram «publish» button): p:<project>, m:<motion>:<version>, a:<attachment>. Same rule as the server's. */
export function publishToken(source: DirectSource): string {
  if (source.project_id) return `p:${source.project_id}`;
  if (source.motion_id) return `m:${source.motion_id}:${source.version ?? ""}`;
  if (source.attachment_id) return `a:${source.attachment_id}`;
  return "";
}

/** «انتشار در اینستاگرام» on a finished video: hand it to DirectGPT's publish page, or publish it from here in one go. */
export function PublishToInstagram({ source, className = "btn btn-sm" }: { source: DirectSource; className?: string }) {
  const [open, setOpen] = React.useState(false);
  const key = JSON.stringify(source);
  React.useEffect(() => {          // came back from connecting for this very video: reopen the sheet
    try { if (sessionStorage.getItem(RETURN_KEY) === key) { sessionStorage.removeItem(RETURN_KEY); setOpen(true); } } catch { /* optional */ }
    // the «انتشار در اینستاگرام» button under a finished output in Telegram opens the chat with ?publish=<this output>: the first matching
    // button opens its sheet once and clears the address, so another copy of the same output does not open a second sheet
    try {
      const address = new URL(window.location.href);
      if (address.searchParams.get("publish") === publishToken(source)) {
        address.searchParams.delete("publish");
        window.history.replaceState(window.history.state, "", address.pathname + address.search + address.hash);
        setOpen(true);
      }
    } catch { /* optional */ }
  }, [key]);
  return <>
    <button type="button" className={className} onClick={() => setOpen(true)}><Icon name="instagram" size={15}/>انتشار در اینستاگرام</button>
    {open ? <PublishSheet source={source} sourceKey={key} onClose={() => setOpen(false)}/> : null}
  </>;
}

function PublishSheet({ source, sourceKey, onClose }: { source: DirectSource; sourceKey: string; onClose: () => void }) {
  const [status, setStatus] = React.useState<DirectStatus | null>(null);
  const [mode, setMode] = React.useState<Mode>("choose");
  const [error, setError] = React.useState("");
  const [busy, setBusy] = React.useState("");
  const [suggestion, setSuggestion] = React.useState<DirectSuggestion | null>(null);
  const [job, setJob] = React.useState<DirectJob | null>(null);
  // the quick-publish form
  const [page, setPage] = React.useState("");
  const [kind, setKind] = React.useState<"reel" | "story">("reel");
  const [caption, setCaption] = React.useState("");
  const [smart, setSmart] = React.useState(true);
  const [keyword, setKeyword] = React.useState("");
  const [dm, setDm] = React.useState("");
  const [promise, setPromise] = React.useState("");
  const [button, setButton] = React.useState<Button>("none");
  const [label, setLabel] = React.useState("");
  const [url, setUrl] = React.useState("");
  const [flow, setFlow] = React.useState("");
  const [follow, setFollow] = React.useState(false);
  const [later, setLater] = React.useState(false);
  const [day, setDay] = React.useState(0);
  const [time, setTime] = React.useState("18:00");

  React.useEffect(() => {
    let live = true;
    api.directStatus().then(value => { if (!live) return; setStatus(value); setPage(value.pages?.[0]?.id || ""); }).catch(e => live && setError(clean(e)));
    return () => { live = false; };
  }, []);
  const suggestionLoaded = React.useRef(false);
  const [suggestStart, setSuggestStart] = React.useState(0);
  const [handoffStep, setHandoffStep] = React.useState(0);       // 1 secure link, 2 sending, 3 opening the publish page
  const [now, setNow] = React.useState(Date.now());
  React.useEffect(() => {
    if ((suggestion || mode !== "quick") && !busy) return;
    const timer = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, [suggestion, busy, mode]);
  const [writeError, setWriteError] = React.useState("");
  const write = React.useCallback(() => {
    setWriteError(""); setSuggestion(null); setSuggestStart(Date.now());
    api.directSuggest(source).then(value => {
      if (!value.caption?.trim()) throw new Error("نوشتن کپشن انجام نشد.");
      setSuggestion(value); setCaption(value.caption); setKeyword(value.keyword); setDm(value.message); setPromise(value.promise);
      setSmart(!!value.keyword); setFollow(!!value.follow_gate);
      if (value.button?.url) { setButton("link"); setUrl(value.button.url); setLabel(value.button.label); }
    }).catch(e => setWriteError(clean(e)));          // never a fake empty suggestion: the handoff stays locked until a real caption exists
  }, [source]);
  // the caption writer runs only for quick publish: a handoff sends the video's details and DirectGPT writes the post itself
  React.useEffect(() => {
    if (mode !== "quick" || !status?.connected || suggestionLoaded.current) return;
    suggestionLoaded.current = true;
    write();
  }, [mode, status, write]);
  const [goal, setGoal] = React.useState<Goal | "">("");
  const [goalLink, setGoalLink] = React.useState("");

  // follow a quick publish until it is published / scheduled / failed: every 3 s, then every 30 s after 15 minutes
  React.useEffect(() => {
    if (!job || job.kind !== "publish" || ["published", "scheduled", "failed"].includes(job.status)) return;
    const started = Date.now();
    let timer = 0, live = true;
    const tick = async () => {
      try { const next = await api.directJob("posts", job.id); if (!live) return; setJob(next); if (["published", "scheduled", "failed"].includes(next.status)) return; }
      catch { /* a missed poll is retried */ }
      if (live) timer = window.setTimeout(tick, Date.now() - started > 15 * 60000 ? 30000 : 4000);
    };
    timer = window.setTimeout(tick, 3000);
    return () => { live = false; window.clearTimeout(timer); };
  }, [job?.id]);        // eslint-disable-line react-hooks/exhaustive-deps

  const goConnect = async () => {
    setBusy("connect"); setError("");
    try { sessionStorage.setItem(RETURN_KEY, sourceKey); } catch { /* optional */ }
    try { await connect(window.location.pathname + window.location.search); } catch (e) { setError(clean(e)); setBusy(""); }
  };

  const handoff = async () => {
    setBusy("handoff"); setError(""); setHandoffStep(1);
    const tab = window.open("about:blank", "_blank");            // opened inside the click, so it is not blocked as a pop-up
    const sending = window.setTimeout(() => setHandoffStep(2), 900);
    try {
      if (goalLink.trim() && !/^https:\/\//.test(goalLink.trim())) throw new Error("لینک باید با https:// شروع شود.");
      const value = await api.directHandoff({ source, inbox_id: page || undefined, goal: goal || undefined, link: goalLink.trim() });
      window.clearTimeout(sending); setHandoffStep(3);
      if (value.open_url) { if (tab) tab.location.href = value.open_url; else window.open(value.open_url, "_blank"); }
      else tab?.close();
      await new Promise(resolve => window.setTimeout(resolve, 600));
      setJob(value);
    } catch (e) { window.clearTimeout(sending); tab?.close(); setError(clean(e)); } finally { setBusy(""); setHandoffStep(0); }
  };

  const days = React.useMemo(() => Array.from({ length: 60 }, (_, i) => {
    const d = new Date(); d.setDate(d.getDate() + i);
    const name = i === 0 ? "امروز" : i === 1 ? "فردا" : d.toLocaleDateString("fa-IR-u-ca-persian", { weekday: "long" });
    return { i, text: `${name} · ${d.toLocaleDateString("fa-IR-u-ca-persian", { day: "numeric", month: "long" })}` };
  }), []);
  const publishAt = () => {
    if (!later) return undefined;
    const [h, m] = time.split(":").map(Number);
    const d = new Date(); d.setDate(d.getDate() + day); d.setHours(h || 0, m || 0, 0, 0);
    return d.toISOString();
  };
  const invalid = (() => {
    if (!page) return "یک پیج انتخاب کنید.";
    if (later) { const at = publishAt(); if (at && new Date(at).getTime() < Date.now() + 2 * 60000) return "زمان انتشار باید در آینده باشد."; }
    if (kind === "reel" && smart) {
      if (!keyword.trim() || /\s/.test(keyword.trim())) return "کلمهٔ کلیدی باید یک کلمه باشد.";
      if (/\u200c/.test(keyword)) return "کلمهٔ کلیدی نباید نیم‌فاصله داشته باشد.";
      if (!caption.includes(`«${keyword.trim()}»`)) return `کلمهٔ «${keyword.trim()}» باید عیناً در کپشن بیاید تا کامنت‌ها جواب بگیرند.`;
      if (!dm.trim()) return "متن پیام دایرکت را بنویسید.";
      if (button === "link" && (!/^https:\/\//.test(url) || !label.trim())) return "برای دکمهٔ لینک، آدرس https و متن دکمه لازم است.";
      if (button === "flow" && (!flow || !label.trim())) return "برای دکمهٔ مسیر، مسیر و متن دکمه را انتخاب کنید.";
    }
    return "";
  })();
  const quick = async () => {
    if (invalid) { setError(invalid); return; }
    setBusy("post"); setError("");
    try {
      const smartDm = kind === "reel" && smart ? { keyword: keyword.trim(), message: dm.trim(), message2: suggestion?.message2 || "", promise: promise.trim(), public_replies: suggestion?.public_replies || [], follow_gate: follow,
        button: button === "link" ? { type: "link", url, label: label.trim() } : button === "flow" ? { type: "flow", flow_id: flow, label: label.trim() } : undefined } : undefined;
      setJob(await api.directPost({ source, suggestion_id: suggestion?.suggestion_id || "", inbox_id: page, content_type: kind, caption, title: suggestion?.title || "", publish_at: publishAt(), smart_dm: smartDm }));
    } catch (e) { setError(clean(e)); } finally { setBusy(""); }
  };

  const pages = status?.pages || [];
  const flows = status?.flows || [];
  const content = (() => {
    if (!status) return <p role="status">در حال بررسی اتصال…</p>;
    if (!status.connected) return <div style={{ display: "grid", gap: 12 }}>
      <p>برای انتشار، اول حساب ادیتور را به دایرکت جی‌پی‌تی وصل کنید. بعد از اتصال به همین ویدیو برمی‌گردید.</p>
      <button className="btn btn-primary" type="button" disabled={!!busy} style={{ background: "#0d0d0d", color: "#fff" }} onClick={() => void goConnect()}>
        <DirectLogo size={18}/>{busy === "connect" ? "در حال باز کردن…" : "اتصال به دایرکت جی‌پی‌تی"}</button></div>;
    if (job?.kind === "handoff") return <div style={{ display: "grid", gap: 12 }}>
      <p role="status">ویدیو به دایرکت جی‌پی‌تی رفت. صفحهٔ انتشار در تب جدید باز شد؛ پیج، کپشن و زمان را آنجا بررسی و منتشر کنید.</p>
      {job.open_url ? <a className="btn btn-secondary" href={job.open_url} target="_blank" rel="noreferrer">باز کردن دوباره در دایرکت</a> : null}</div>;
    if (job?.kind === "publish") {
      const done = job.status === "published", failed = job.status === "failed", scheduled = job.status === "scheduled";
      return <div style={{ display: "grid", gap: 12 }}>
        <p role="status"><b>{done ? "منتشر شد ✅" : scheduled ? "زمان‌بندی شد 🗓" : failed ? "انتشار انجام نشد" : "در حال انتشار…"}</b>{job.note && !done && !failed ? ` · ${job.note}` : ""}</p>
        {!done && !failed && !scheduled ? <div className="meter" style={{ ["--value" as string]: `${job.progress ?? 0}%` }} role="progressbar" aria-valuenow={job.progress ?? 0} aria-valuemin={0} aria-valuemax={100}><span/></div> : null}
        {failed ? <p role="alert">{job.error || "دلیلش را در دایرکت جی‌پی‌تی ببینید."}</p> : null}
        {job.smart_dm?.active ? <p className="set-hint">کامنت و دایرکت هوشمند فعال است: هر کس «{job.smart_dm.keyword}» کامنت کند، پیام را می‌گیرد.</p> : null}
        <div className="set-actions">
          {job.permalink ? <a className="btn btn-primary" href={job.permalink} target="_blank" rel="noreferrer">دیدن پست</a> : null}
          {job.direct_url ? <a className="btn btn-secondary" href={job.direct_url} target="_blank" rel="noreferrer">دیدن در دایرکت جی‌پی‌تی</a> : null}
          {failed ? <button className="btn btn-secondary" type="button" onClick={() => setJob(null)}>دوباره</button> : null}
        </div></div>;
    }
    if (!pages.length) return <div style={{ display: "grid", gap: 12 }}>
      <p>در فضای کاری «{status.workspace?.name}» هنوز پیج اینستاگرامی وصل نیست. اول در دایرکت جی‌پی‌تی پیج را وصل کنید.</p>
      <a className="btn btn-secondary" href="https://direct.rafiei.co/app" target="_blank" rel="noreferrer">رفتن به دایرکت جی‌پی‌تی</a></div>;
    if (mode === "choose") {
      const sendingSteps = ["آماده‌سازی لینک امن ویدیو", "فرستادن ویدیو و متن آن به دایرکت جی‌پی‌تی", "باز کردن صفحهٔ انتشار در تب جدید"];
      const sendingNow = busy === "handoff";
      return <div className="dp-main">
        {sendingNow ? <div className="dp-progress" role="status" aria-live="polite">
          <div className="dp-progress-head"><b>در حال فرستادن به دایرکت جی‌پی‌تی</b><span dir="ltr">{fa(Math.round(handoffStep / 3 * 100))}٪</span></div>
          <div className="meter" style={{ ["--value" as string]: `${Math.round(handoffStep / 3 * 100)}%` }} role="progressbar"
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(handoffStep / 3 * 100)} data-estimate=""><span/></div>
          <ol className="dp-steps">{sendingSteps.map((text, n) => ({ text, state: n + 1 < handoffStep ? "done" : n + 1 === handoffStep ? "active" : "todo" })).map(step =>
            <li key={step.text} data-state={step.state}><span aria-hidden="true">{step.state === "done" ? "✓" : step.state === "active" ? <span className="spinner dp-spin"/> : "•"}</span>{step.text}</li>)}</ol>
        </div> : <div className="dp-ready">
          <div className="dp-ready-head"><b>هدف این پست چیست؟</b><small>اختیاری. کپشن، کلمهٔ کلیدی، دایرکت و جواب کامنت‌ها را دایرکت جی‌پی‌تی از روی متن ویدیو می‌نویسد و آنجا قابل ویرایش است.</small></div>
          <div className="dp-row" role="radiogroup" aria-label="هدف">
            {GOALS.map(g => <label key={g.id} className="dp-chip"><input type="radio" name="dp-goal" checked={goal === g.id} onChange={() => setGoal(goal === g.id ? "" : g.id)}
              onClick={() => { if (goal === g.id) setGoal(""); }}/>{g.text}</label>)}
          </div>
          {goal === "lead" || goal === "consult" || goal === "content" ? <label>لینک (اختیاری)<input className="input" dir="ltr" value={goalLink} onChange={e => setGoalLink(e.target.value)} placeholder="https://"/></label> : null}
          {goal === "api" || goal === "agent" ? <small className="set-hint">{goal === "api" ? "آدرس API را در دایرکت جی‌پی‌تی وارد کن و «بنویس» را بزن." : "دستیار را در دایرکت جی‌پی‌تی انتخاب کن و «بنویس» را بزن."}</small> : null}
        </div>}
        <button type="button" className="btn btn-primary dp-cta" disabled={!!busy} onClick={() => void handoff()}>
          <DirectLogo size={18}/>{sendingNow ? "در حال فرستادن…" : "باز کردن در دایرکت جی‌پی‌تی"}</button>
        <button type="button" className="dp-quick-link" disabled={!!busy} onClick={() => setMode("quick")}>یا انتشار سریع از همین‌جا</button>
      </div>;
    }
    return <form className="dp-form" onSubmit={e => { e.preventDefault(); void quick(); }}>
      <label>پیج<select className="input" value={page} onChange={e => setPage(e.target.value)}>
        {pages.map(p => <option key={p.id} value={p.id}>@{p.username || p.name}</option>)}</select></label>
      <div className="dp-row" role="radiogroup" aria-label="نوع">
        {(["reel", "story"] as const).map(k => <label key={k} className="dp-chip"><input type="radio" name="dp-kind" checked={kind === k} onChange={() => setKind(k)}/>{k === "reel" ? "ریلز" : "استوری"}</label>)}
      </div>
      {kind === "reel" ? <label>کپشن<textarea className="input bidi" dir="auto" rows={5} maxLength={2200} value={caption} placeholder={suggestion ? "" : "در حال نوشتن کپشن پیشنهادی…"} onChange={e => setCaption(e.target.value)}/></label> : null}
      {kind === "reel" && writeError ? <small className="set-hint" role="alert">کپشن پیشنهادی نوشته نشد ({writeError}). خودت بنویس یا <button type="button" className="dp-quick-link" onClick={write}>دوباره امتحان کن</button>.</small> : null}
      {kind === "reel" ? <label className="dp-switch"><input type="checkbox" checked={smart} onChange={e => setSmart(e.target.checked)}/>کامنت و دایرکت هوشمند</label> : null}
      {kind === "reel" && smart ? <fieldset className="dp-smart">
        <label>کلمهٔ کلیدی<input className="input" value={keyword} maxLength={40} onChange={e => setKeyword(e.target.value.replace(/[\s\u200c]/g, ""))} placeholder="مثلاً: تدوین"/></label>
        <label>پیام دایرکت<textarea className="input bidi" dir="auto" rows={3} maxLength={1000} value={dm} onChange={e => setDm(e.target.value)}/></label>
        <label>چه چیزی قول می‌دهی؟ (اختیاری)<input className="input" value={promise} maxLength={80} onChange={e => setPromise(e.target.value)} placeholder="مثلاً: چک‌لیست تدوین"/></label>
        <label>دکمه<select className="input" value={button} onChange={e => setButton(e.target.value as Button)}>
          <option value="none">بدون دکمه</option><option value="link">لینک</option>{flows.length ? <option value="flow">شروع مسیر</option> : null}</select></label>
        {button === "link" ? <label>آدرس لینک<input className="input" dir="ltr" value={url} onChange={e => setUrl(e.target.value)} placeholder="https://"/></label> : null}
        {button === "flow" ? <label>مسیر<select className="input" value={flow} onChange={e => setFlow(e.target.value)}><option value="">انتخاب کنید</option>
          {flows.map(f => <option key={f.id} value={f.id}>{f.name}</option>)}</select></label> : null}
        {button !== "none" ? <label>متن دکمه<input className="input" value={label} maxLength={20} onChange={e => setLabel(e.target.value)}/></label> : null}
        <label className="dp-switch"><input type="checkbox" checked={follow} onChange={e => setFollow(e.target.checked)}/>اول پیج را فالو کند</label>
      </fieldset> : null}
      <div className="dp-row" role="radiogroup" aria-label="زمان">
        <label className="dp-chip"><input type="radio" name="dp-when" checked={!later} onChange={() => setLater(false)}/>همین حالا</label>
        <label className="dp-chip"><input type="radio" name="dp-when" checked={later} onChange={() => setLater(true)}/>زمان‌بندی</label>
      </div>
      {later ? <div className="dp-row"><select className="input" value={day} onChange={e => setDay(Number(e.target.value))} aria-label="روز">{days.map(d => <option key={d.i} value={d.i}>{d.text}</option>)}</select>
        <input className="input" type="time" value={time} onChange={e => setTime(e.target.value)} aria-label="ساعت" dir="ltr"/></div> : null}
      <div className="set-actions">
        <button className="btn btn-primary" type="submit" disabled={!!busy}>{busy === "post" ? "در حال فرستادن…" : later ? "زمان‌بندی" : "انتشار"}</button>
        <button className="btn btn-secondary" type="button" disabled={!!busy} onClick={() => setMode("choose")}>برگشت</button>
      </div>
    </form>;
  })();

  return <Sheet open onClose={onClose} label="انتشار در اینستاگرام">
    <div className="dp-sheet" dir="rtl">
      <header className="dp-head"><DirectLogo/><h2>انتشار در اینستاگرام</h2>
        {status?.connected && status.workspace?.name ? <small>با دایرکت جی‌پی‌تی · {status.workspace.name}</small> : null}</header>
      {content}
      {error ? <p role="alert" className="dp-error">{error}</p> : null}
    </div>
  </Sheet>;
}
