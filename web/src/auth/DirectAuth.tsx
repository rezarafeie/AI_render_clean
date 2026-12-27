import { currentLang } from "../i18n/lang";
import React from "react";
import { Icon } from "../components/Icon";
import { IdField } from "./IdField";
import { authx, Lookup } from "./authxApi";
import { localPhone } from "./countries";

type Step = "id" | "password" | "signup" | "code";
const faNum = (n: number) => String(n).replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);
const isEmail = (v: string) => v.includes("@");
const shown = (id: string) => isEmail(id) ? id : localPhone(id.replace(/\s/g, ""));
const LATIN_DIGITS = (text: string) => text.replace(/[۰-۹]/g, d => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));

function Spinner() { return <span className="spinner" aria-hidden="true"/>; }

function PasswordInput({ value, onChange, placeholder, autoFocus, autoComplete = "current-password" }: { value: string; onChange: (v: string) => void; placeholder: string; autoFocus?: boolean; autoComplete?: string }) {
  const [on, setOn] = React.useState(false);
  return <div className="dx-pass">
    <input className="dx-input" type={on ? "text" : "password"} dir="ltr" value={value} onChange={e => onChange(e.target.value)} placeholder={placeholder} autoFocus={autoFocus} autoComplete={autoComplete}/>
    <button type="button" tabIndex={-1} onClick={() => setOn(v => !v)} aria-label={on ? "پنهان کردن رمز" : "نمایش رمز"}><Icon name={on ? "eyeOff" : "eye"} size={18}/></button>
  </div>;
}

/**
 * Sign in or create an account with one field («email or mobile»): the account is looked up, then a password page, a sign-up page
 * or a code page follows. Same screen on the full page and in the mobile sheet.
 */
export function DirectAuth({ onDone, autoFocus = true }: { onDone: () => void; autoFocus?: boolean }) {
  const [step, setStep] = React.useState<Step>("id");
  const [id, setId] = React.useState("");
  const [info, setInfo] = React.useState<Lookup | null>(null);
  const [name, setName] = React.useState("");
  const [other, setOther] = React.useState("");                 // the second field of sign-up: a number when the id was an email, an email when it was a number
  const [password, setPassword] = React.useState("");
  const [code, setCode] = React.useState("");
  const [purpose, setPurpose] = React.useState<"login" | "signup">("login");
  const [sentTo, setSentTo] = React.useState("");
  const [channel, setChannel] = React.useState<"sms" | "email">("sms");
  const [error, setError] = React.useState("");
  const [note, setNote] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [wait, setWait] = React.useState(0);

  React.useEffect(() => { if (wait <= 0) return; const t = window.setTimeout(() => setWait(w => w - 1), 1000); return () => window.clearTimeout(t); }, [wait]);

  async function run(work: () => Promise<void>) {
    setError(""); setBusy(true);
    try { await work(); } catch (e) { setError(e instanceof Error ? e.message : "مشکلی پیش آمد؛ دوباره امتحان کن."); }
    finally { setBusy(false); }
  }
  const go = (next: Step) => { setStep(next); setError(""); setNote(""); };
  const arrive = (sent: { otp: "sms" | "email"; sentTo: string }) => { setChannel(sent.otp); setSentTo(sent.sentTo); setCode(""); setWait(60); go("code"); };

  const cont = (event?: React.FormEvent) => { event?.preventDefault(); void run(async () => {
    const found = await authx.lookup(id);
    setInfo(found);
    if (!found.exists) { setOther(""); setName(""); go("signup"); return; }
    if (found.password) { setPassword(""); go("password"); return; }
    setPurpose("login"); arrive(await authx.sendLogin(id));
  }); };
  const loginWithPassword = (event: React.FormEvent) => { event.preventDefault(); void run(async () => { await authx.loginWithPassword(id, password); onDone(); }); };
  const useCodeInstead = () => void run(async () => { setPurpose("login"); arrive(await authx.sendLogin(id)); });
  const signupFields = () => isEmail(id) ? { email: id, phone: other } : { email: other, phone: id };
  const sendSignup = (event?: React.FormEvent) => { event?.preventDefault(); void run(async () => {
    setPurpose("signup");
    const sent = await authx.sendSignup({ ...signupFields(), name });
    if (sent.existing) setNote("این ایمیل از قبل حساب دارد؛ با کدی که به ایمیلت رفت، شماره به همان حساب وصل می‌شود.");
    arrive(sent);
  }); };
  const submitCode = (event: React.FormEvent) => { event.preventDefault(); void run(async () => {
    if (purpose === "signup") await authx.signupWithCode({ ...signupFields(), name, code });
    else await authx.loginWithCode(id, code);
    onDone();
  }); };
  const resend = () => void run(async () => {
    const sent = purpose === "signup" ? await authx.sendSignup({ ...signupFields(), name }) : await authx.sendLogin(id);
    setChannel(sent.otp); setSentTo(sent.sentTo); setWait(60);
  });
  const back = () => {
    if (step === "code") go(purpose === "signup" ? "signup" : info?.password ? "password" : "id");
    else go("id");
  };

  const heading = step === "id" ? { t: "ورود به ادیتور جی‌پی‌تی", s: "با ایمیل یا شمارهٔ موبایل" }
    : step === "password" ? { t: info?.name ? `خوش آمدی، ${info.name}` : "خوش برگشتی", s: null }
    : step === "signup" ? { t: "ساخت حساب", s: null }
    : { t: purpose === "login" && info?.name ? `خوش آمدی، ${info.name}` : "کد تأیید", s: null };
  const change = <button type="button" className="dx-link" onClick={() => go("id")}>تغییر</button>;

  return <div className="dx" dir={currentLang() === "fa" ? "rtl" : "ltr"} lang={currentLang()}>
    {step !== "id" ? <button type="button" className="dx-back" onClick={back} aria-label="بازگشت"><Icon name="chevron" size={18}/></button> : null}
    <header className="dx-head">
      <span className="dx-logo" aria-hidden="true"><Icon name="spark" size={24}/></span>
      <h1>{heading.t}</h1>
      <p>{step === "id" ? heading.s
        : step === "password" ? <><b dir="ltr">{shown(id)}</b> {change}</>
        : step === "signup" ? <>حسابی با <b dir="ltr">{shown(id)}</b> نیست؛ همین حالا بساز. {change}</>
        : <>کد ۵ رقمی {channel === "sms" ? "پیامک‌شده" : "ایمیل‌شده"} به <b dir="ltr">{sentTo}</b></>}</p>
    </header>
    {error ? <div className="dx-msg" data-tone="error" role="alert">{error}</div> : null}
    {note ? <div className="dx-msg" data-tone="ok" role="status">{note}</div> : null}

    {step === "id" ? <form className="dx-form" onSubmit={cont}>
      <IdField value={id} onChange={setId} autoFocus={autoFocus}/>
      <button className="dx-btn" disabled={busy || id.trim().length < 3}>{busy ? <Spinner/> : "ادامه"}</button>
      <p className="dx-fine">حساب نداری؟ همین‌جا ساخته می‌شود.</p>
    </form> : null}

    {step === "password" ? <form className="dx-form" onSubmit={loginWithPassword}>
      <PasswordInput value={password} onChange={setPassword} placeholder="رمز عبور" autoFocus={autoFocus}/>
      <button className="dx-btn" disabled={busy || password.length < 1}>{busy ? <Spinner/> : "ورود"}</button>
      <button type="button" className="dx-link dx-center" onClick={useCodeInstead} disabled={busy}>ورود با کد یک‌بارمصرف</button>
    </form> : null}

    {step === "signup" ? <form className="dx-form" onSubmit={sendSignup}>
      <input className="dx-input" value={name} onChange={e => setName(e.target.value)} placeholder="نام و نام خانوادگی" autoComplete="name" autoFocus={autoFocus}/>
      {isEmail(id)
        ? <IdField value={other} onChange={setOther} phoneOnly/>
        : <input className="dx-input" type="email" dir="ltr" inputMode="email" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={other} onChange={e => setOther(e.target.value)} placeholder="ایمیل" autoComplete="email"/>}
      <button className="dx-btn" disabled={busy || !name.trim() || other.trim().length < 5}>{busy ? <Spinner/> : "دریافت کد تأیید"}</button>
    </form> : null}

    {step === "code" ? <form className="dx-form" onSubmit={submitCode}>
      <input className="dx-input dx-code" dir="ltr" inputMode="numeric" autoComplete="one-time-code" maxLength={5} value={code} autoFocus={autoFocus}
        onChange={e => setCode(LATIN_DIGITS(e.target.value).replace(/\D/g, "").slice(0, 5))} placeholder="– – – – –" aria-label="کد تأیید"/>
      <button className="dx-btn" disabled={busy || code.length !== 5}>{busy ? <Spinner/> : purpose === "signup" ? "ساخت حساب" : "ورود"}</button>
      <button type="button" className="dx-link dx-center" onClick={resend} disabled={busy || wait > 0}>
        {wait > 0 ? `ارسال دوباره تا ${faNum(wait)} ثانیه` : channel === "email" ? "کد نرسید؟ (اسپم را هم ببین) دوباره بفرست" : "کد نرسید؟ دوباره بفرست"}</button>
    </form> : null}
  </div>;
}
