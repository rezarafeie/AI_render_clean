import { currentLang } from "../i18n/lang";
import React from "react";
import { api, AgentMode, StudioAgentRun } from "../api";
import { Icon } from "../components/Icon";
import { Menu } from "../components/Menu";
import { Link } from "react-router-dom";
import { hasPaid, isPaidEngine, Paywall, usePaid } from "../components/Paywall";
import { friendlyError } from "../ui";

export const agentModes = [
  {id: "lite" as const, name: "Lite", hint: "سریع، برای ادیت‌های روزمره"},
  {id: "pro" as const, name: "Pro", hint: "قوی‌ترین؛ کندتر و پرهزینه‌تر (آزمایشی)"},
  {id: "claude" as const, name: "Claude", hint: "خودِ Claude، بدون مهارت‌ها، ابزارها و قواعد ادیتورجی‌پی‌تی (آزمایشی)"},
];

export function AgentModeSelector({value, onChange}: {value: AgentMode; onChange: (mode: AgentMode) => void}) {
  const paid = usePaid();
  const [offer, setOffer] = React.useState<AgentMode | null>(null);
  const choose = async (mode: AgentMode) => {
    if (isPaidEngine(mode) && !paid && !(await hasPaid())) setOffer(mode); else onChange(mode);
  };
  return <><Menu label="Agent mode" side="top" trigger={props => <button type="button" className="composer-agent" {...props}>
    <span>{agentModes.find(m => m.id === value)?.name || "Lite"}</span><Icon name="chevronDown" size={12}/>
  </button>}>
    {close => <>{agentModes.map(mode => <button type="button" key={mode.id} role="menuitem" className="menu-item agent-option"
      aria-current={mode.id === value ? "true" : undefined} data-locked={(isPaidEngine(mode.id) && !paid) || undefined} onClick={() => {close(); void choose(mode.id);}}>
      <span aria-hidden="true" className="agent-tick">{mode.id === value ? "✓" : ""}</span>
      <span><b>{mode.name}{isPaidEngine(mode.id) && !paid ? <i className="paid-tag"><Icon name="crown" size={11}/><span>ویژهٔ مشترکان</span></i> : null}</b><small>{mode.hint}</small></span>
    </button>)}
    <a className="menu-item agent-option agent-guide-link" href="/guide" role="menuitem" onClick={close}><span aria-hidden="true" className="agent-tick"/><span><b>کدام موتور؟</b><small>راهنما و مشاور انتخاب موتور</small></span></a></>}
  </Menu><Paywall engine={offer} onClose={() => setOffer(null)}/></>;
}

export function AgentSettings() {
  const [mode, setMode] = React.useState<AgentMode>("lite");
  const [loaded, setLoaded] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState("");
  React.useEffect(() => {
    let live = true;
    api.agentPreferences().then(value => {if (live) {setMode(value.default_agent_mode); setLoaded(true);}})
      .catch(() => {if (live) setError("تنظیمات ایجنت دریافت نشد؛ دوباره صفحه را باز کنید.");});
    return () => {live = false;};
  }, []);
  const [offer, setOffer] = React.useState<AgentMode | null>(null);
  const change = async (next: AgentMode) => {
    if (isPaidEngine(next) && !(await hasPaid())) { setOffer(next); return; }
    setSaving(true); setError("");
    try {const saved = await api.saveAgentPreferences(next); setMode(saved.default_agent_mode);}
    catch {setError("ذخیرهٔ حالت پیش‌فرض انجام نشد. دوباره تلاش کنید.");}
    finally {setSaving(false);}
  };
  return <section className="set-section" aria-labelledby="set-agent" dir="rtl">
    <h2 id="set-agent">ایجنت</h2>
    <div className="set-controls">
      <div className="set-control"><label htmlFor="default-agent-mode"><b>حالت پیش‌فرض ایجنت</b><small>برای گفتگوهای جدید. گفتگوهای موجود انتخاب خودشان را نگه می‌دارند.</small></label>
        <select id="default-agent-mode" className="input" aria-label="حالت پیش‌فرض ایجنت" value={mode} disabled={!loaded || saving}
          onChange={event => void change(event.target.value as AgentMode)}>
          {agentModes.filter(item => item.id !== "claude").map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></div>
    </div>
    {error ? <p className="notice" data-tone="error" role="alert">{error}</p> : null}
    <Paywall engine={offer} onClose={() => setOffer(null)}/>
  </section>;
}

/** The chat stopped because the credit ran out: buy, and it goes on by itself; the button is for credit that is already there. */
export function CreditStopCard({conversationId, onChanged}: {conversationId: string; onChanged: () => void}) {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const resume = async () => {
    if (busy) return;
    setBusy(true); setError("");
    try { await api.creditResume(conversationId); onChanged(); }
    catch (e) { setError(friendlyError(e, "continue")); }
    finally { setBusy(false); }
  };
  return <div className="action-card credit-stop" role="status">
    <h3><Icon name="crown" size={16}/><span>اعتبار شما تمام شد</span></h3>
    <p>کار متوقف شده و هرچه ساخته شده محفوظ است. بعد از خرید اعتبار، کار خودش از همین‌جا ادامه پیدا می‌کند.</p>
    {error ? <p className="notice" data-tone="error" role="alert">{error}</p> : null}
    <div className="rc-actions"><Link to="/credits" className="btn btn-sm btn-primary">خرید اعتبار</Link>
      <button type="button" className="btn btn-sm btn-secondary" disabled={busy} onClick={() => void resume()}>{busy ? "در حال ادامه…" : "شارژ کردم، ادامه بده"}</button></div>
  </div>;
}

/** Only actual pending Medium executions get controls; no second chat interface. */
export function AgentRunControls({runs, chatCredits, onChanged}: {runs: StudioAgentRun[]; chatCredits?: number; onChanged: () => void}) {
  const [busy, setBusy] = React.useState<string | null>(null);
  const [error, setError] = React.useState("");
  const [confirming, setConfirming] = React.useState<string | null>(null);
  const act = async (id: string, decision: "approve" | "retry" | "cancel") => {
    if (busy) return;
    setConfirming(null); setBusy(id); setError("");
    try {await api.resumeAgentRun(id, decision); onChanged();}
    catch {setError("عملیات انجام نشد؛ گفتگو را تازه‌سازی و دوباره بررسی کنید.");}
    finally {setBusy(null);}
  };
  const pro = [...runs].reverse().find(r => r.agent_mode === "pro" && r.pro?.spent_credits != null);
  const fa = (n: number) => n.toLocaleString("fa-IR");
  // The whole chat: every Pro run of it (each run's own figure already counts its engines); a new run ("ادامه بده") adds to it, it never starts again from zero.
  const proRuns = runs.filter(r => r.agent_mode === "pro" && r.pro?.spent_credits != null);
  const chatTotal = Math.max(chatCredits ?? 0, proRuns.reduce((sum, r) => sum + (r.pro?.spent_credits || 0), 0));      // the ledger's figure counts every engine too
  // Amount + unit: «۸۵۰ هزار», «۱٫۰۳ میلیون» (a bare «۱,۰۳۴ هزار» read as if it were small).
  const persian = currentLang() === "fa";
  const amount = (n: number) => !persian ? (n >= 1_000_000 ? `${(n / 1_000_000).toLocaleString("en-US", { maximumFractionDigits: n >= 10_000_000 ? 1 : 2 })}M` : `${Math.max(1, Math.round(n / 1000)).toLocaleString("en-US")}K`) : n >= 1_000_000 ? `${(n / 1_000_000).toLocaleString("fa-IR", { maximumFractionDigits: n >= 10_000_000 ? 1 : 2 })} میلیون`
    : `${fa(Math.max(1, Math.round(n / 1000)))} هزار`;
  const used = (n: number) => persian ? `مصرف کل این چت ${amount(n)} اعتبار` : `Total used in this chat: ${amount(n)} credits`;
  const proLine = pro ? <p className="pro-cost" dir={persian ? "rtl" : "ltr"} style={{ margin: "4px 0", fontSize: 12, color: "var(--muted, #8b8b8b)" }}>
    {pro.status === "running" || pro.status === "queued" ? (persian ? "Pro در حال کار · " : "Pro is working · ") : "Pro · "}
    {used(chatTotal)}
  </p> : null;
  // Lite and Medium chats get the same line: everything the chat used (its own calls and every engine it started), from the credit ledger.
  const medium = [...runs].reverse().find(r => r.agent_mode === "medium");
  const mediumBusy = medium && ["queued", "running", "waiting_job"].includes(medium.status);
  const chatLine = !pro && (chatCredits || 0) > 0 ? <p className="pro-cost" dir={persian ? "rtl" : "ltr"} style={{ margin: "4px 0", fontSize: 12, color: "var(--muted, #8b8b8b)" }}>
    {mediumBusy ? (persian ? "Medium در حال کار · " : "Medium is working · ") : ""}{used(chatCredits || 0)}
  </p> : null;
  return <>{proLine}{chatLine}{runs.filter(r => r.agent_mode === "medium" && ["waiting_approval", "failed"].includes(r.status)).map(record =>
    <div className="action-card" key={record.id} aria-label="EditorGPT Medium plan">
      <h3>{record.status === "waiting_approval" ? "تأیید برنامهٔ EditorGPT Medium" : "اجرای Medium کامل نشد"}</h3>
      <p className="bidi" dir="auto">{record.status === "failed" ? record.error : record.plan?.summary}</p>
      {record.status === "waiting_approval" ? <ol>{record.plan?.steps.map((step, i) => <li key={i} dir="auto">{step.label}</li>)}</ol> : null}
      {confirming === record.id ? <p className="notice" role="status" dir="rtl">از مراحل ذخیره‌شده ادامه می‌دهد. عملیات با نتیجهٔ نامشخص خودکار تکرار نمی‌شوند و ادامه ممکن است مصرف Gateway داشته باشد.</p> : null}
      <div className="rc-actions"><button className="btn btn-sm btn-primary" disabled={busy !== null}
        onClick={() => record.status === "failed" && confirming !== record.id ? setConfirming(record.id) : void act(record.id, record.status === "failed" ? "retry" : "approve")}>
        {busy === record.id ? "در حال ارسال…" : record.status === "failed" ? (confirming === record.id ? "بله، ادامه بده" : "ادامه از مرحلهٔ ذخیره‌شده") : "تأیید برنامه"}</button>
        {confirming === record.id ? <button className="btn btn-sm btn-ghost" disabled={busy !== null} onClick={() => setConfirming(null)}>انصراف</button> : null}
        <button className="btn btn-sm btn-secondary" disabled={busy !== null} onClick={() => void act(record.id, "cancel")}>لغو</button></div>
    </div>)}{error ? <p role="alert">{error}</p> : null}</>;
}
