import React from "react";
import { api } from "../api";
import { Icon, IconName } from "../components/Icon";
import { currentLang } from "../i18n/lang";
import { ensureFreshToken } from "../auth";

/*
 * «اولین ویدیوی تو»: a guided three-step start for a new person (no edits yet). 1) pick what to make, 2) give the one thing it needs (a video, a
 * text or a link) plus a couple of tappable choices, 3) see the exact message that will be sent: the same text they would write in the chat box,
 * so they learn how the studio is used. "Make it" hands the message and file to the normal composer, which uploads and sends it as usual.
 * Written in both languages here (the app's own language decides); the DOM translator skips it.
 */

export const ONBOARDING_DONE = "editorgpt.onboarding.done";
export const COACH_KEY = "editorgpt.onboarding.coach";        // the chat id the first-video tips are shown in, until dismissed

type Kind = "talking" | "motion" | "ad" | "localize";
type Choice = { id: string; en: string; fa: string; promptEn: string; promptFa: string };

const fa = () => currentLang() === "fa";
const t = (en: string, persian: string) => (fa() ? persian : en);

const KINDS: { id: Kind; icon: IconName; en: string; fa: string; needEn: string; needFa: string; time: string }[] = [
  { id: "talking", icon: "video", en: "Edit my talking video", fa: "تدوین ویدیوی صحبتی خودم", needEn: "You need: a video of yourself talking", needFa: "لازم داری: یک ویدیو که خودت حرف می‌زنی", time: "5–15" },
  { id: "motion", icon: "motion", en: "Motion graphic from a text", fa: "موشن‌گرافیک از یک متن", needEn: "You need: only a few sentences", needFa: "لازم داری: فقط چند جمله متن", time: "15–30" },
  { id: "ad", icon: "link", en: "Ad reel from a product link", fa: "ریلز تبلیغاتی از لینک محصول", needEn: "You need: the link of a product page", needFa: "لازم داری: لینک صفحهٔ یک محصول", time: "10–25" },
  { id: "localize", icon: "captions", en: "Subtitles or dubbing", fa: "زیرنویس و دوبله", needEn: "You need: a video with speech", needFa: "لازم داری: یک ویدیو که در آن حرف زده می‌شود", time: "5–15" },
];

// Motion films (text → motion, product link → ad) are hidden from the first-video wizard until the motion engine's layouts are fixed (2026-12-23).
const PAUSED = new Set<Kind>(["motion", "ad"]);

const STYLE: Record<Kind, Choice[]> = {
  talking: [
    { id: "captions", en: "Animated subtitles", fa: "زیرنویس متحرک", promptEn: "animated subtitles", promptFa: "زیرنویس متحرک" },
    { id: "music", en: "Calm background music", fa: "موسیقی آرام زمینه", promptEn: "calm background music", promptFa: "موسیقی آرام زمینه" },
    { id: "cuts", en: "Remove pauses and mistakes", fa: "حذف مکث‌ها و اشتباه‌ها", promptEn: "remove the pauses and mistakes", promptFa: "مکث‌ها و اشتباه‌ها حذف بشه" },
    { id: "broll", en: "Add B-roll and graphics", fa: "کات‌اوی و گرافیک", promptEn: "add B-roll and simple graphics", promptFa: "کات‌اوی و گرافیک ساده اضافه بشه" },
  ],
  motion: [
    { id: "s20", en: "About 20 seconds", fa: "حدود ۲۰ ثانیه", promptEn: "about 20 seconds long", promptFa: "حدود ۲۰ ثانیه" },
    { id: "s40", en: "About 40 seconds", fa: "حدود ۴۰ ثانیه", promptEn: "about 40 seconds long", promptFa: "حدود ۴۰ ثانیه" },
    { id: "voice", en: "With a narrator voice", fa: "با صدای گوینده", promptEn: "with a narrator voice", promptFa: "با صدای گوینده" },
  ],
  ad: [
    { id: "s20", en: "About 20 seconds", fa: "حدود ۲۰ ثانیه", promptEn: "about 20 seconds long", promptFa: "حدود ۲۰ ثانیه" },
    { id: "voice", en: "With a narrator voice", fa: "با صدای گوینده", promptEn: "with a narrator voice", promptFa: "با صدای گوینده" },
    { id: "cta", en: "End with a call to action", fa: "آخرش دعوت به خرید", promptEn: "ending with a call to action", promptFa: "آخرش دعوت به خرید داشته باشه" },
  ],
  localize: [
    { id: "fa_sub", en: "Persian subtitles", fa: "زیرنویس فارسی", promptEn: "Persian subtitles", promptFa: "زیرنویس فارسی" },
    { id: "fa_dub", en: "Persian dubbing", fa: "دوبلهٔ فارسی", promptEn: "Persian dubbing", promptFa: "دوبلهٔ فارسی" },
    { id: "en_sub", en: "English subtitles", fa: "زیرنویس انگلیسی", promptEn: "English subtitles", promptFa: "زیرنویس انگلیسی" },
  ],
};

const DEFAULTS: Record<Kind, string[]> = { talking: ["captions", "music"], motion: ["s20", "voice"], ad: ["s20", "voice", "cta"], localize: ["fa_sub"] };
const SAMPLE_TEXT = {
  en: "Most people drink too little water. Just two more glasses a day gives you more energy, better focus and clearer skin. Start today: one glass right after you wake up.",
  fa: "بیشتر ما کمتر از نیاز بدنمون آب می‌خوریم. فقط روزی دو لیوان آب بیشتر یعنی انرژی بیشتر، تمرکز بهتر و پوست شفاف‌تر. از همین امروز شروع کن: یک لیوان آب درست بعد از بیدار شدن.",
};

function listJoin(items: string[], persian: boolean) {
  if (items.length < 2) return items.join("");
  return persian ? `${items.slice(0, -1).join("، ")} و ${items[items.length - 1]}` : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** The message the studio receives: written the way a person would write it in the chat box. */
export function buildPrompt(kind: Kind, picked: string[], value: string, persian: boolean): string {
  const chosen = STYLE[kind].filter(c => picked.includes(c.id)).map(c => (persian ? c.promptFa : c.promptEn));
  const extras = listJoin(chosen, persian);
  if (persian) {
    if (kind === "talking") return `این ویدیوی صحبتی من رو برای ریلز اینستاگرام تدوین کن${extras ? `، با ${extras}` : ""}.`;
    if (kind === "motion") return `از این متن یک موشن‌گرافیک عمودی برای ریلز بساز${extras ? `، ${extras}` : ""}:\n\n${value.trim()}`;
    if (kind === "ad") return `از این محصول یک ریلز تبلیغاتی عمودی بساز${extras ? `، ${extras}` : ""}:\n${value.trim()}`;
    return `برای این ویدیو ${extras || "زیرنویس فارسی"} بساز.`;
  }
  if (kind === "talking") return `Edit this talking video of mine into an Instagram reel${extras ? `, with ${extras}` : ""}.`;
  if (kind === "motion") return `Make a vertical motion graphic reel from this text${extras ? `, ${extras}` : ""}:\n\n${value.trim()}`;
  if (kind === "ad") return `Make a vertical ad reel for this product${extras ? `, ${extras}` : ""}:\n${value.trim()}`;
  return `Make ${extras || "Persian subtitles"} for this video.`;
}

const needsFile = (kind: Kind) => kind === "talking" || kind === "localize";
const looksLikeLink = (value: string) => /^(https?:\/\/)?[\w-]+(\.[\w-]+)+\S*$/i.test(value.trim());

const BOT_URL = "https://t.me/editorgptbot";

async function telegramLinked(): Promise<boolean | null> {
  try {
    const token = await ensureFreshToken();
    if (!token) return null;
    const response = await fetch("/api/integrations/telegram/link", { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
    if (!response.ok) return null;
    return Boolean((await response.json()).linked);
  } catch { return null; }
}

/** Optional step: connect the EditorGPT Telegram bot, so finished videos arrive in Telegram and new ones can be ordered there. */
function TelegramStep() {
  const [linked, setLinked] = React.useState<boolean | null>(null);
  const [opened, setOpened] = React.useState(false);
  React.useEffect(() => {
    let live = true;
    const check = () => void telegramLinked().then(value => { if (live && value !== null) setLinked(value); });
    check();
    const timer = window.setInterval(check, opened ? 3000 : 15000);      // after the bot was opened, notice the connection within seconds
    const onFocus = () => check();
    window.addEventListener("focus", onFocus);
    return () => { live = false; window.clearInterval(timer); window.removeEventListener("focus", onFocus); };
  }, [opened]);
  if (linked) return <div className="onboard-tg onboard-tg-done" role="status">
    <span className="onboard-tg-icon"><Icon name="check" size={20}/></span>
    <div><b>{t("Telegram is connected", "تلگرام وصل است")}</b>
      <small>{t("Your finished videos also arrive in the EditorGPT bot, and you can order new ones there.", "ویدیوهای آماده توی ربات ادیتور هم برات میان و از همون‌جا هم می‌تونی سفارش ویدیو بدی.")}</small></div>
  </div>;
  return <div className="onboard-tg">
    <p className="onboard-tg-why">{t("Get every finished video in Telegram, and make videos right from the bot. Optional, takes 30 seconds.",
      "هر ویدیوی آماده رو توی تلگرام بگیر و از خود ربات هم ویدیو بساز. اختیاریه و ۳۰ ثانیه طول می‌کشه.")}</p>
    <ol className="onboard-tg-steps">
      <li>{t("Open the bot and press Start", "ربات رو باز کن و Start رو بزن")}</li>
      <li>{t("Tap “Connect account” in the bot's reply", "توی جواب ربات، «اتصال حساب» رو بزن")}</li>
      <li>{t("Confirm on the page that opens", "توی صفحه‌ای که باز می‌شه تأیید کن")}</li>
    </ol>
    <a className="btn onboard-tg-open" href={BOT_URL} target="_blank" rel="noopener noreferrer" onClick={() => setOpened(true)}>
      <Icon name="external" size={16}/>{t("Open the Telegram bot", "باز کردن ربات تلگرام")}</a>
    {opened ? <small className="onboard-hint onboard-tg-wait"><span className="spinner"/>{t("Waiting for the connection… this page updates by itself.", "منتظر اتصال… این صفحه خودش به‌روز می‌شه.")}</small> : null}
  </div>;
}

export function FirstVideoWizard({ onStart, onSkip }: { onStart: (prompt: string, files: File[]) => void; onSkip: () => void }) {
  const persian = fa();
  const [step, setStep] = React.useState<1 | 2 | 3 | 4>(1);
  const [kind, setKind] = React.useState<Kind | null>(null);
  const [picked, setPicked] = React.useState<string[]>([]);
  const [file, setFile] = React.useState<File | null>(null);
  const [value, setValue] = React.useState("");
  const [prompt, setPrompt] = React.useState("");
  const [balance, setBalance] = React.useState<number | null>(null);
  const fileInput = React.useRef<HTMLInputElement>(null);

  React.useEffect(() => {
    let live = true;
    api.creditsMe().then(state => { if (live && state.tracked && !state.unlimited) setBalance(state.balance); }).catch(() => undefined);
    return () => { live = false; };
  }, []);

  const top = React.useRef<HTMLElement>(null);
  React.useEffect(() => { top.current?.scrollIntoView({ block: "start", behavior: "smooth" }); }, [step]);
  const info = KINDS.find(k => k.id === kind);
  const ready = kind ? (needsFile(kind) ? Boolean(file) : kind === "ad" ? looksLikeLink(value) : value.trim().length >= 20) : false;
  const choose = (next: Kind) => { setKind(next); setPicked(DEFAULTS[next]); setFile(null); setValue(""); setStep(2); };
  const toTelegram = () => { if (kind && ready) { setPrompt(buildPrompt(kind, picked, value, persian)); setStep(3); } };
  const toggle = (id: string) => setPicked(list => {
    if (kind === "motion" && (id === "s20" || id === "s40")) return [...list.filter(x => x !== "s20" && x !== "s40"), id];
    if (kind === "localize") return list.includes(id) ? list.filter(x => x !== id) : [...list, id];
    return list.includes(id) ? list.filter(x => x !== id) : [...list, id];
  });

  return <section ref={top} className="onboard" dir={persian ? "rtl" : "ltr"} data-no-translate aria-label={t("Your first video", "اولین ویدیوی تو")}>
    <div className="onboard-head">
      <div>
        <span className="onboard-kicker"><Icon name="spark" size={14}/>{t("Your first video", "اولین ویدیوی تو")}</span>
        <h1>{step === 1 ? t("What would you like to make?", "می‌خوای چی بسازی؟") : step === 2 ? info && t(info.en, info.fa) : step === 3 ? t("Get it in Telegram", "تحویل در تلگرام") : t("Ready to make it", "آماده‌ی ساخت")}</h1>
      </div>
      <button type="button" className="btn btn-ghost btn-sm" onClick={onSkip}>{t("Skip, I know my way", "رد شو، خودم بلدم")}</button>
    </div>
    <ol className="onboard-steps" aria-label={t("Steps", "مراحل")}>
      {[t("Choose", "انتخاب"), t("Your material", "محتوای تو"), t("Telegram", "تلگرام"), t("Make it", "ساخت")].map((label, i) =>
        <li key={label} data-state={i + 1 < step ? "done" : i + 1 === step ? "current" : "next"}><i>{i + 1 < step ? <Icon name="check" size={12}/> : persian ? "۱۲۳۴"[i] : i + 1}</i><span>{label}</span></li>)}
    </ol>

    {step === 1 ? <>
      {balance !== null ? <p className="onboard-gift"><Icon name="wallet" size={16}/>
        {t("You have a welcome gift of ", "هدیهٔ شروع تو: ")}<b>{balance.toLocaleString(persian ? "fa-IR" : "en-US")}</b>{t(" credits, enough for your first videos.", " اعتبار، برای ساخت اولین ویدیوهات.")}</p> : null}
      <div className="onboard-kinds">
        {KINDS.filter(item => !PAUSED.has(item.id)).map(item => <button key={item.id} type="button" className="onboard-kind" onClick={() => choose(item.id)}>
          <span className="onboard-kind-icon"><Icon name={item.icon} size={22}/></span>
          <span className="onboard-kind-copy"><b>{t(item.en, item.fa)}</b>
          <small>{t(item.needEn, item.needFa)}</small></span>
          <Icon name={persian ? "chevronLeft" : "chevron"} size={16}/>
        </button>)}
      </div>
    </> : null}

    {step === 2 && kind && info ? <div className="onboard-card">
      {needsFile(kind) ? <>
        <label className="onboard-label">{t("1. Choose your video", "۱. ویدیوت رو انتخاب کن")}</label>
        <button type="button" className="onboard-drop" data-filled={file ? true : undefined} onClick={() => fileInput.current?.click()}
          onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); const f = Array.from(e.dataTransfer.files).find(x => x.type.startsWith("video/")); if (f) setFile(f); }}>
          <Icon name={file ? "check" : "video"} size={22}/>
          <span>{file ? file.name : t("Tap to choose a video, or drop it here", "برای انتخاب ویدیو بزن یا اینجا رهاش کن")}</span>
          <small>{file ? `${Math.round(file.size / 1024 / 1024)} MB` : kind === "talking" ? t("Best: vertical, 30 s to 3 min, you talking to the camera", "بهترین: عمودی، ۳۰ ثانیه تا ۳ دقیقه، رو به دوربین") : t("Any video with clear speech", "هر ویدیویی که صحبت واضح دارد")}</small>
        </button>
        <input ref={fileInput} type="file" hidden accept="video/*,.mp4,.mov,.m4v,.webm,.mkv" onChange={e => { const f = e.target.files?.[0]; e.target.value = ""; if (f) setFile(f); }}/>
      </> : kind === "motion" ? <>
        <label className="onboard-label" htmlFor="onboard-text">{t("1. Write what the video should say", "۱. متنی که ویدیو باید بگه رو بنویس")}</label>
        <textarea id="onboard-text" className="onboard-input" rows={5} dir="auto" value={value} onChange={e => setValue(e.target.value)}
          placeholder={t("A few sentences: an idea, a tip, an announcement…", "چند جمله: یک ایده، یک نکته، یک خبر…")}/>
        <div className="onboard-row">
          <small className="onboard-hint">{value.trim().length < 20 ? t("At least one full sentence.", "حداقل یک جملهٔ کامل.") : t("Good. Short sentences work best.", "خوبه. جمله‌های کوتاه بهتر جواب می‌دن.")}</small>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setValue(persian ? SAMPLE_TEXT.fa : SAMPLE_TEXT.en)}>{t("Use a sample text", "از متن نمونه استفاده کن")}</button>
        </div>
      </> : <>
        <label className="onboard-label" htmlFor="onboard-link">{t("1. Paste the product link", "۱. لینک محصول رو بذار")}</label>
        <input id="onboard-link" className="onboard-input" dir="ltr" inputMode="url" value={value} onChange={e => setValue(e.target.value)} placeholder="https://…"/>
        <small className="onboard-hint">{t("A product page from a shop or a website. Its photos and details are read from the page.", "صفحهٔ یک محصول از فروشگاه یا سایت. عکس‌ها و توضیحاتش از همون صفحه خونده می‌شه.")}</small>
      </>}

      <label className="onboard-label">{t("2. Pick what you want (optional)", "۲. چیزهایی که می‌خوای رو انتخاب کن (اختیاری)")}</label>
      <div className="onboard-choices">
        {STYLE[kind].map(choice => <button key={choice.id} type="button" className="chip" aria-pressed={picked.includes(choice.id)} onClick={() => toggle(choice.id)}>
          {picked.includes(choice.id) ? <Icon name="check" size={14}/> : null}{t(choice.en, choice.fa)}</button>)}
      </div>

      <div className="onboard-actions">
        <button type="button" className="btn btn-secondary" onClick={() => setStep(1)}>{t("Back", "قبلی")}</button>
        <button type="button" className="btn" disabled={!ready} onClick={toTelegram}>{t("Next", "بعدی")}</button>
      </div>
    </div> : null}

    {step === 3 ? <div className="onboard-card">
      <TelegramStep/>
      <div className="onboard-actions">
        <button type="button" className="btn btn-secondary" onClick={() => setStep(2)}>{t("Back", "قبلی")}</button>
        <button type="button" className="btn" onClick={() => setStep(4)}>{t("Next", "بعدی")}</button>
      </div>
    </div> : null}

    {step === 4 && kind && info ? <div className="onboard-card">
      <label className="onboard-label" htmlFor="onboard-prompt">{t("This is the message the studio will get", "این پیامی است که به استودیو فرستاده می‌شه")}</label>
      <textarea id="onboard-prompt" className="onboard-input" rows={Math.min(8, prompt.split("\n").length + 2)} dir="auto" value={prompt} onChange={e => setPrompt(e.target.value)}/>
      {file ? <p className="onboard-file"><Icon name="paperclip" size={14}/>{file.name}</p> : null}
      <div className="onboard-learn">
        <b><Icon name="thinking" size={15}/>{t("How the studio works", "استودیو این‌طوری کار می‌کنه")}</b>
        <ul>
          <li>{t("Next time just write a message like this in the box on the home page, and attach a file if needed. You can edit it above.", "دفعه‌های بعد فقط یک پیام مثل همین توی کادر صفحهٔ اصلی بنویس و اگه لازم بود فایل بذار. همین بالا هم می‌تونی ویرایشش کنی.")}</li>
          <li>{t("While it works you see each step live. If it needs something, it asks you in the chat: just answer.", "موقع ساخت هر مرحله رو زنده می‌بینی. اگه چیزی لازم داشت توی چت ازت می‌پرسه؛ فقط جواب بده.")}</li>
          <li>{t("When the video is ready, ask for changes in plain words, e.g. “make the subtitles bigger”.", "وقتی ویدیو آماده شد، هر تغییری خواستی ساده بنویس؛ مثلاً «زیرنویس رو بزرگ‌تر کن».")}</li>
        </ul>
        <small><Icon name="clock" size={13}/>{t(`Usually takes about ${info.time} minutes. You can leave the page; it keeps working.`, `معمولاً حدود ${info.time.replace("–", " تا ").replace(/\d/g, d => "۰۱۲۳۴۵۶۷۸۹"[Number(d)])} دقیقه طول می‌کشه. می‌تونی صفحه رو ببندی؛ کار ادامه پیدا می‌کنه.`)}</small>
      </div>
      <div className="onboard-actions">
        <button type="button" className="btn btn-secondary" onClick={() => setStep(3)}>{t("Back", "قبلی")}</button>
        <button type="button" className="btn btn-lg" disabled={prompt.trim().length < 5} onClick={() => onStart(prompt.trim(), file ? [file] : [])}>
          <Icon name="spark" size={16}/>{t("Make my video", "ویدیوم رو بساز")}</button>
      </div>
    </div> : null}
  </section>;
}

/** Shown above the composer in the first chat until dismissed: what to expect while the first video is made. */
export function FirstVideoCoach({ onClose }: { onClose: () => void }) {
  const persian = fa();
  return <div className="onboard-coach" dir={persian ? "rtl" : "ltr"} data-no-translate role="note">
    <Icon name="spark" size={16}/>
    <div className="grow">
      <b>{t("Your first video is on its way", "اولین ویدیوت در حال ساخته")}</b>
      <span>{t("Watch the steps above. If the studio asks a question, answer it here. When it's ready, type any change you want, e.g. “make it shorter”.",
        "مراحل رو همین بالا ببین. اگه استودیو سؤالی پرسید همین‌جا جواب بده. وقتی آماده شد هر تغییری خواستی بنویس؛ مثلاً «کوتاه‌ترش کن».")}</span>
    </div>
    <button type="button" className="icon-btn" style={{ ["--size" as string]: "26px" }} onClick={onClose} aria-label={t("Close", "بستن")}><Icon name="close" size={14}/></button>
  </div>;
}
