import React from "react";
import { Icon } from "../components/Icon";
import { Sheet } from "../components/Sheet";
import { IdField } from "../auth/IdField";
import { authx, Profile } from "../auth/authxApi";
import { loadProfile, setProfile, useProfile } from "../auth/profileStore";
import { useAuth } from "../auth/AuthContext";
import { ensureFreshToken } from "../auth";
import { notify } from "../ui";
import "../styles/profile.css";

const faNum = (n: number) => String(n).replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[Number(d)]);
const LATIN = (text: string) => text.replace(/[۰-۹]/g, d => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));

/** A picture cut to a centred square, at most 512 px, as a JPEG: what is uploaded is small and always the same shape. */
async function squarePicture(file: File): Promise<Blob> {
  const bitmap = await createImageBitmap(file);
  const side = Math.min(bitmap.width, bitmap.height);
  const size = Math.min(512, side);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  canvas.getContext("2d")!.drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side, 0, 0, size, size);
  return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error("عکس خوانده نشد.")), "image/jpeg", 0.88));
}

export function Avatar({ image, name, size = 84 }: { image?: string | null; name?: string; size?: number }) {
  return <span className="pf-avatar" style={{ width: size, height: size, fontSize: size * 0.38 }} aria-hidden="true">
    {image ? <img src={image} alt="" draggable={false}/> : (name || "?").trim().slice(0, 1).toUpperCase()}
  </span>;
}

type Edit = null | "name" | "avatar" | "email" | "phone" | "password";

export function ProfileSettings() {
  const profile = useProfile();
  const { notifyChanged } = useAuth();
  const [edit, setEdit] = React.useState<Edit>(null);
  const [uploading, setUploading] = React.useState(false);
  const fileRef = React.useRef<HTMLInputElement>(null);
  React.useEffect(() => { void loadProfile(true); }, []);

  /** A changed name or email lives in the access token too, so take a fresh one before drawing the sidebar again. */
  async function saved(next: Profile, message: string) {
    setProfile(next);
    await ensureFreshToken(true).catch(() => null);
    notifyChanged(); setEdit(null); notify(message);
  }
  async function pick(file: File | undefined) {
    if (!file) return;
    setEdit(null); setUploading(true);
    try {
      const { image } = await authx.setAvatar(await squarePicture(file));
      if (profile) setProfile({ ...profile, image }); notify("عکس عوض شد");
    } catch (error) { notify(error instanceof Error ? error.message : "عکس آپلود نشد."); }
    finally { setUploading(false); if (fileRef.current) fileRef.current.value = ""; }
  }
  function avatarClick() { if (profile?.image) setEdit("avatar"); else fileRef.current?.click(); }
  async function removeAvatar() {
    try { await authx.deleteAvatar(); if (profile) setProfile({ ...profile, image: null }); setEdit(null); notify("عکس حذف شد"); }
    catch (error) { notify(error instanceof Error ? error.message : "حذف نشد."); }
  }
  if (!profile) return <section className="set-section" aria-label="حساب"><div className="pf-loading"><span className="spinner"/></div></section>;

  return <section className="set-section pf" dir="rtl" lang="fa" data-no-translate aria-label="حساب من">
    <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={event => void pick(event.target.files?.[0])}/>
    <div className="pf-top">
      <button type="button" className="pf-avatar-btn" onClick={avatarClick} aria-label="تغییر عکس پروفایل">
        <Avatar image={profile.image} name={profile.name}/>
        <span className="pf-cam">{uploading ? <span className="spinner"/> : <Icon name="camera" size={14}/>}</span>
      </button>
      <b className="pf-name">{profile.name}</b>
      <small className="pf-mail" dir="ltr">{profile.email}</small>
    </div>
    <h2 className="pf-title">حساب من</h2>
    <div className="pf-list">
      <Row icon="user" label="نام" value={profile.name} onClick={() => setEdit("name")}/>
      <Row icon="mail" label="ایمیل" value={profile.email} ltr badge={profile.emailVerified ? "تأییدشده" : undefined} onClick={() => setEdit("email")}/>
      <Row icon="phone" label="شمارهٔ موبایل" value={profile.phone || "اضافه کن"} ltr={Boolean(profile.phone)} muted={!profile.phone} badge={profile.phone && profile.phoneVerified ? "تأییدشده" : undefined} onClick={() => setEdit("phone")}/>
      <Row icon="lock" label="رمز عبور" value={profile.password ? "••••••••" : "تعیین نشده"} muted={!profile.password} onClick={() => setEdit("password")}/>
    </div>

    <Sheet open={edit === "avatar"} onClose={() => setEdit(null)} label="عکس پروفایل">
      <div className="pf-sheet"><h3>عکس پروفایل</h3>
        <button className="pf-opt" onClick={() => { setEdit(null); fileRef.current?.click(); }}>عکس جدید</button>
        <button className="pf-opt pf-danger" onClick={() => void removeAvatar()}>حذف عکس</button></div>
    </Sheet>
    <Sheet open={edit === "name"} onClose={() => setEdit(null)} label="ویرایش نام">{edit === "name" ? <NameEdit profile={profile} onSaved={next => saved(next, "نام ذخیره شد")}/> : null}</Sheet>
    <Sheet open={edit === "email"} onClose={() => setEdit(null)} label="ویرایش ایمیل">{edit === "email" ? <CodeEdit kind="email" profile={profile} onSaved={next => saved(next, "ایمیل عوض شد")}/> : null}</Sheet>
    <Sheet open={edit === "phone"} onClose={() => setEdit(null)} label="ویرایش شماره">{edit === "phone" ? <CodeEdit kind="phone" profile={profile} onSaved={next => saved(next, "شماره ذخیره شد")}/> : null}</Sheet>
    <Sheet open={edit === "password"} onClose={() => setEdit(null)} label="رمز عبور">{edit === "password" ? <PasswordEdit profile={profile} onSaved={next => saved(next, "رمز ذخیره شد")}/> : null}</Sheet>
  </section>;
}

function Row({ icon, label, value, onClick, ltr, muted, badge }: { icon: "user" | "mail" | "phone" | "lock"; label: string; value: string; onClick: () => void; ltr?: boolean; muted?: boolean; badge?: string }) {
  return <button type="button" className="pf-row" onClick={onClick}>
    <span className="pf-ic"><Icon name={icon} size={18}/></span>
    <span className="pf-copy"><small>{label}</small><b dir={ltr ? "ltr" : undefined} data-muted={muted || undefined}>{value}</b></span>
    {badge ? <em className="pf-badge">{badge}</em> : null}
    <Icon name="chevronLeft" size={16}/>
  </button>;
}

function useBusy() {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const run = async (work: () => Promise<void>) => {
    setError(""); setBusy(true);
    try { await work(); } catch (e) { setError(e instanceof Error ? e.message : "مشکلی پیش آمد."); } finally { setBusy(false); }
  };
  return { busy, error, run, setError };
}
const Err = ({ text }: { text: string }) => text ? <div className="dx-msg" data-tone="error" role="alert">{text}</div> : null;

function NameEdit({ profile, onSaved }: { profile: Profile; onSaved: (p: Profile) => Promise<void> }) {
  const [name, setName] = React.useState(profile.name);
  const { busy, error, run } = useBusy();
  return <form className="pf-sheet" onSubmit={event => { event.preventDefault(); void run(async () => onSaved(await authx.setName(name))); }}>
    <h3>نام</h3><Err text={error}/>
    <input className="dx-input" value={name} onChange={e => setName(e.target.value)} maxLength={80} autoFocus placeholder="نام و نام خانوادگی"/>
    <button className="dx-btn" disabled={busy || !name.trim() || name.trim() === profile.name}>{busy ? <span className="spinner"/> : "ذخیره"}</button>
  </form>;
}

/** Changing an email or a number: a code goes to the NEW value (an Iranian number by SMS, a foreign one to the account email), then it is confirmed. */
function CodeEdit({ kind, profile, onSaved }: { kind: "email" | "phone"; profile: Profile; onSaved: (p: Profile) => Promise<void> }) {
  const [value, setValue] = React.useState(kind === "phone" && profile.phone ? profile.phone.replace(/^0/, "+98") : "");
  const [step, setStep] = React.useState<"value" | "code">("value");
  const [sentTo, setSentTo] = React.useState("");
  const [code, setCode] = React.useState("");
  const [wait, setWait] = React.useState(0);
  const { busy, error, run } = useBusy();
  React.useEffect(() => { if (wait <= 0) return; const t = window.setTimeout(() => setWait(w => w - 1), 1000); return () => window.clearTimeout(t); }, [wait]);
  const send = (event?: React.FormEvent) => { event?.preventDefault(); void run(async () => {
    const sent = kind === "email" ? await authx.sendEmail(value) : await authx.sendPhone(value);
    setSentTo(sent.sentTo); setCode(""); setWait(60); setStep("code");
  }); };
  const confirm = (event: React.FormEvent) => { event.preventDefault(); void run(async () => onSaved(kind === "email" ? await authx.confirmEmail(value, code) : await authx.confirmPhone(value, code))); };
  const phoneDigits = value.replace(/\D/g, "");
  if (step === "code") return <form className="pf-sheet" onSubmit={confirm}>
    <h3>{kind === "email" ? "تأیید ایمیل" : "تأیید شماره"}</h3>
    <p className="pf-hint">کد ۵ رقمی فرستاده‌شده به <b dir="ltr">{sentTo}</b> را بنویس.</p><Err text={error}/>
    <input className="dx-input dx-code" dir="ltr" inputMode="numeric" autoComplete="one-time-code" maxLength={5} value={code} autoFocus placeholder="– – – – –"
      onChange={e => setCode(LATIN(e.target.value).replace(/\D/g, "").slice(0, 5))}/>
    <button className="dx-btn" disabled={busy || code.length !== 5}>{busy ? <span className="spinner"/> : "تأیید"}</button>
    <div className="pf-links">
      <button type="button" className="dx-link" disabled={busy || wait > 0} onClick={() => send()}>{wait > 0 ? `ارسال دوباره تا ${faNum(wait)} ثانیه` : "ارسال دوباره"}</button>
      <button type="button" className="dx-link" onClick={() => setStep("value")}>{kind === "email" ? "تغییر ایمیل" : "تغییر شماره"}</button>
    </div>
  </form>;
  return <form className="pf-sheet" onSubmit={send}>
    <h3>{kind === "email" ? "ایمیل جدید" : profile.phone ? "شمارهٔ جدید" : "افزودن شمارهٔ موبایل"}</h3>
    <p className="pf-hint">{kind === "email" ? "یک کد به ایمیل جدید فرستاده می‌شود." : "برای شمارهٔ ایران کد پیامک می‌شود؛ برای شمارهٔ خارجی کد به ایمیلت می‌آید."}</p><Err text={error}/>
    {kind === "email"
      ? <input className="dx-input" type="email" dir="ltr" inputMode="email" autoCapitalize="none" spellCheck={false} value={value} onChange={e => setValue(e.target.value)} autoFocus placeholder="ایمیل"/>
      : <IdField value={value} onChange={setValue} phoneOnly autoFocus/>}
    <button className="dx-btn" disabled={busy || (kind === "email" ? !value.includes("@") : phoneDigits.length < 8)}>{busy ? <span className="spinner"/> : "فرستادن کد"}</button>
  </form>;
}

function PasswordEdit({ profile, onSaved }: { profile: Profile; onSaved: (p: Profile) => Promise<void> }) {
  const [current, setCurrent] = React.useState("");
  const [next, setNext] = React.useState("");
  const { busy, error, run } = useBusy();
  return <form className="pf-sheet" onSubmit={event => { event.preventDefault(); void run(async () => onSaved(await authx.setPassword(current, next))); }}>
    <h3>{profile.password ? "تغییر رمز عبور" : "تعیین رمز عبور"}</h3>
    {!profile.password ? <p className="pf-hint">با رمز می‌توانی بدون کد تأیید هم وارد شوی.</p> : null}<Err text={error}/>
    {profile.password ? <input className="dx-input" type="password" dir="ltr" autoComplete="current-password" value={current} onChange={e => setCurrent(e.target.value)} placeholder="رمز فعلی" autoFocus/> : null}
    <input className="dx-input" type="password" dir="ltr" autoComplete="new-password" value={next} onChange={e => setNext(e.target.value)} placeholder="رمز جدید (حداقل ۸ کاراکتر)" autoFocus={!profile.password}/>
    <button className="dx-btn" disabled={busy || next.length < 8 || (profile.password && !current)}>{busy ? <span className="spinner"/> : "ذخیره"}</button>
  </form>;
}
