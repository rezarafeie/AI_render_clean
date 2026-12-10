import React from "react";
import { Link } from "react-router-dom";
import { BASE, authFetch } from "../api";
import { Icon } from "../components/Icon";
import { notify } from "../ui";
import zibalLogo from "../assets/pay/zibal.png";
import zarinpalLogo from "../assets/pay/zarinpal.png";
import snapppayLogo from "../assets/pay/snapppay.png";
import rafieipayLogo from "../assets/pay/rafieipay.png";
import "../styles/billing.css";

type Gateway = { id: string; max?: number; needsMobile?: boolean };
type Pack = { id: string; title: string; credits: number; price: number; currency: string };
type Order = { id: string; package_id: string | null; title?: string; credits: number; price: number; status: string; gateway: string | null; method: string | null; ref_id: string | null; created_at: string; paid_at: string | null };
export type Billing = { balance: number; used_total: number; unlimited: boolean; exhausted: boolean; packages: Pack[]; checkout: boolean; gateways: Gateway[];
  payer: { name: string; email: string; mobile: string | null }; orders: Order[] };

const toman = (n: number) => `${Math.round(n).toLocaleString("fa-IR")} تومان`;
const faNum = (n: number) => n.toLocaleString("fa-IR");
function short(n: number): string {
  if (n >= 1_000_000) return `${(Math.round(n / 100_000) / 10).toLocaleString("fa-IR")} میلیون`;
  if (n >= 1000) return `${Math.round(n / 1000).toLocaleString("fa-IR")} هزار`;
  return faNum(n);
}
const METHOD: Record<string, { name: string; logo?: string; note: (price: number) => string }> = {
  zibal: { name: "زیبال", logo: zibalLogo, note: () => "کارت بانکی، شاپرک" },
  zarinpal: { name: "زرین‌پال", logo: zarinpalLogo, note: () => "کارت بانکی، شاپرک" },
  snapppay: { name: "اسنپ‌پی", logo: snapppayLogo, note: price => price > 0 ? `۴ قسط، هر قسط ${toman(Math.ceil(price / 4 / 1000) * 1000)}` : "پرداخت در ۴ قسط" },
  "": { name: "رفیعی‌پی", logo: rafieipayLogo, note: () => "همهٔ روش‌ها، همراه ارز دیجیتال" },
};

export async function loadBilling(): Promise<Billing> {
  const r = await authFetch(`${BASE}/studio/billing`);
  if (!r.ok) throw new Error("اطلاعات پرداخت خوانده نشد.");
  return r.json();
}

function Logo({ id }: { id: string }) {
  const logo = METHOD[id]?.logo;
  return <span className="bl-logo">{logo ? <img src={logo} alt="" draggable={false}/> : <Icon name="card" size={18}/>}</span>;
}

/** Buy credits: 1. the package (compact rows), 2. the payment method (logos), a summary and one pay button; the payer's details come from the account. */
export function BuyCredits({ data, onReload }: { data: Billing; onReload: () => void }) {
  const buyable = data.packages.filter(p => p.price > 0);
  const recommended = data.packages.length > 2 ? data.packages[1].id : "";
  const [pack, setPack] = React.useState(() => (buyable.find(p => p.id === recommended) || buyable[0])?.id || "");
  const [method, setMethod] = React.useState(data.gateways[0]?.id ?? "");
  const [busy, setBusy] = React.useState(false);
  React.useEffect(() => { if (!data.gateways.some(g => g.id === method) && data.gateways.length) setMethod(data.gateways[0].id); }, [data.gateways, method]);
  const chosen = data.packages.find(p => p.id === pack);
  const gw = data.gateways.find(g => g.id === method);
  const price = chosen?.price || 0;
  const needsMobile = Boolean(gw?.needsMobile && !data.payer.mobile);
  const overMax = Boolean(gw?.max && price > gw.max);
  const disabled = !data.checkout || !chosen || price <= 0 || needsMobile || overMax || busy || !gw;
  const base = buyable[0] ? buyable[0].price / buyable[0].credits : 0;

  async function pay() {
    if (disabled) return;
    setBusy(true);
    try {
      const r = await authFetch(`${BASE}/studio/billing/checkout`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ package_id: pack, gateway: method }) });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body.detail || "پرداخت شروع نشد.");
      window.location.href = body.url;
    } catch (error) {
      notify(error instanceof Error ? error.message : "پرداخت شروع نشد."); setBusy(false); onReload();
    }
  }

  return <div className="bl" dir="rtl">
    <h3 className="bl-step"><span>۱</span>بسته را انتخاب کن</h3>
    <div className="bl-packs" role="radiogroup" aria-label="بسته">
      {data.packages.map(p => {
        const ok = p.price > 0;
        const off = ok && base ? Math.round((1 - p.price / p.credits / base) * 100) : 0;
        return <button key={p.id} type="button" role="radio" aria-checked={pack === p.id} className="bl-pack" data-on={pack === p.id || undefined} data-off={!ok || undefined}
          disabled={!ok} onClick={() => setPack(p.id)}>
          <span className="bl-radio">{pack === p.id ? <Icon name="check" size={13}/> : null}</span>
          <span className="bl-pack-name"><b>{p.title}{p.id === recommended && ok ? <em className="bl-tag">پیشنهاد ما</em> : null}</b>
            <small>{short(p.credits)} اعتبار{off >= 5 ? `، ${faNum(off)}٪ به‌صرفه‌تر` : ""}</small></span>
          <span className="bl-pack-price"><b>{ok ? toman(p.price) : "به‌زودی"}</b>{ok ? <small>هر میلیون {toman(Math.round(p.price / (p.credits / 1_000_000)))}</small> : null}</span>
        </button>;
      })}
    </div>
    <p className="bl-shared"><Icon name="check" size={14}/>بعد از تأیید پرداخت، اعتبار خودکار به حسابت اضافه می‌شود و برای همهٔ موتورها قابل استفاده است.</p>

    <h3 className="bl-step"><span>۲</span>روش پرداخت</h3>
    <div className="bl-methods" role="radiogroup" aria-label="روش پرداخت">
      {data.gateways.map(g => <button key={g.id || "page"} type="button" role="radio" aria-checked={method === g.id} className="bl-method" data-on={method === g.id || undefined} onClick={() => setMethod(g.id)}>
        <Logo id={g.id}/>
        <span className="bl-method-text"><b>{METHOD[g.id]?.name || g.id}</b><small>{METHOD[g.id]?.note(price)}</small></span>
        <span className="bl-radio">{method === g.id ? <Icon name="check" size={13}/> : null}</span>
      </button>)}
    </div>
    {needsMobile ? <p className="bl-err">برای اسنپ‌پی، اول شمارهٔ موبایل ایرانت را در <Link to="/settings">تنظیمات</Link> اضافه کن.</p> : null}
    {overMax ? <p className="bl-err">مبلغ این بسته از سقف اسنپ‌پی بیشتر است؛ روش دیگری انتخاب کن.</p> : null}

    <section className="bl-sum">
      <div><span>بسته</span><b>{chosen ? `${chosen.title}، ${short(chosen.credits)} اعتبار` : "—"}</b></div>
      <div><span>روش پرداخت</span><b>{METHOD[method]?.name || "—"}</b></div>
      <div><span>پرداخت‌کننده</span><b>{data.payer.name || "—"}{data.payer.mobile ? <small dir="ltr">{data.payer.mobile}</small> : null}</b></div>
      <div className="bl-total"><span>مبلغ قابل پرداخت</span><b>{price ? toman(price) : "—"}</b></div>
    </section>
    <button className="bl-pay" disabled={disabled} onClick={() => void pay()}>
      {busy ? <span className="spinner"/> : <Icon name="card" size={18}/>}
      {data.checkout ? (price ? `پرداخت ${toman(price)}` : "پرداخت") : "پرداخت فعلاً در دسترس نیست"}
    </button>
    <p className="bl-safe"><Icon name="shield" size={15}/>پرداخت امن با رفیعی‌پی، اطلاعات کارت فقط نزد درگاه بانکی است</p>

    {data.orders.some(o => o.status !== "pending" || o.gateway === "rafieipay") ? <section className="bl-history"><h3>پرداخت‌ها</h3>
      {data.orders.filter(o => o.status !== "pending" || o.gateway === "rafieipay").slice(0, 12).map(o => {
        const tone = o.status === "paid" ? "ok" : o.status === "pending" ? "wait" : "bad";
        return <div className="bl-order" key={o.id}>
          <span className="bl-order-ic" data-tone={tone}><Icon name={tone === "ok" ? "check" : tone === "wait" ? "clock" : "close"} size={15}/></span>
          <span className="bl-order-main"><b>{o.title || `${short(o.credits)} اعتبار`}</b>
            <small>{new Date(o.paid_at || o.created_at).toLocaleDateString("fa-IR", { year: "numeric", month: "long", day: "numeric" })}{o.ref_id ? `، پیگیری ${o.ref_id}` : ""}</small></span>
          <span className="bl-order-amt"><b>{toman(o.price)}</b><small data-tone={tone}>{tone === "ok" ? "پرداخت‌شده" : tone === "wait" ? "در انتظار" : "ناموفق"}</small></span>
        </div>;
      })}</section> : null}
  </div>;
}
