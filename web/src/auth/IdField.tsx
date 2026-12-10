import React from "react";
import { COUNTRIES, DEFAULT_CODE, latinDigits, splitPhone } from "./countries";
import { Icon } from "../components/Icon";

/**
 * One field for «email or mobile number».
 * A first digit turns it into a number field with the country code inside it (Iran by default, the leading 0 is dropped as you type);
 * a first "+" accepts a full international number; letters or "@" keep it an email field.
 * `onChange` gets the email as typed, or "+" + country code + digits.
 */
export function IdField({ value, onChange, phoneOnly, autoFocus, id, placeholder, label }: {
  value: string; onChange: (value: string) => void; phoneOnly?: boolean; autoFocus?: boolean; id?: string; placeholder?: string; label?: string;
}) {
  const initial = React.useMemo(() => {
    const v = (value || "").trim();
    if (v.startsWith("+") && /^\+[\d\s]+$/.test(v) && !phoneOnly) return { text: v, phone: false, cc: DEFAULT_CODE };
    if (/^\+?\d/.test(v)) { const s = splitPhone(v); return { text: s.rest, phone: true, cc: s.code }; }
    return { text: phoneOnly ? "" : v, phone: Boolean(phoneOnly), cc: DEFAULT_CODE };
  }, []);                                                                       // eslint-disable-line react-hooks/exhaustive-deps
  const [text, setText] = React.useState(initial.text);
  const [phone, setPhone] = React.useState(initial.phone);
  const [cc, setCc] = React.useState(initial.cc);
  const country = COUNTRIES.find(c => c.code === cc) || COUNTRIES[0];

  const emit = (t: string, isPhone: boolean, code: string) => onChange(isPhone ? (t ? "+" + code + t : "") : t);

  function typed(raw: string) {
    const v = latinDigits(raw);
    if (phone) {
      let digits = v.replace(/\D/g, "");
      if (digits.startsWith("00")) digits = digits.slice(2);
      if (digits.startsWith("0")) digits = digits.replace(/^0+/, "");
      if (digits.startsWith(cc) && digits.length > cc.length + 8) digits = digits.slice(cc.length).replace(/^0+/, "");
      setText(digits); emit(digits, true, cc);
      return;
    }
    if (/^\d/.test(v.trimStart()) && !v.trimStart().startsWith("+")) {
      let digits = v.replace(/\D/g, "");
      if (digits.startsWith("00")) digits = digits.slice(2);
      digits = digits.replace(/^0+/, "");
      setPhone(true); setText(digits); emit(digits, true, cc);
      return;
    }
    setText(v); emit(v, false, cc);
  }
  function pickCountry(code: string) { setCc(code); emit(text, true, code); }
  function key(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Backspace" && phone && !text && !phoneOnly) setPhone(false);     // leave number mode when there is nothing left to delete
  }
  const international = !phone && text.trim().startsWith("+");
  const ltr = phone || international || /[A-Za-z@]/.test(text);
  return <div className={`idf${phone ? " is-phone" : ""}`} dir={ltr ? "ltr" : undefined}>
    {phone ? <span className="idf-cc" data-no-translate>
      <span aria-hidden="true">{country.flag}</span><b>+{country.code}</b><Icon name="chevronDown" size={12}/>
      <select aria-label="کد کشور" value={cc} onChange={event => pickCountry(event.target.value)}>
        {COUNTRIES.map(c => <option key={c.code} value={c.code}>{c.flag} {c.name} +{c.code}</option>)}
      </select>
    </span> : null}
    <input id={id} className="dx-input" value={text} onChange={event => typed(event.target.value)} onKeyDown={key} autoFocus={autoFocus}
      type={phone ? "tel" : "text"} inputMode={phone ? "tel" : undefined} autoComplete={phoneOnly ? "tel" : "username"} autoCapitalize="none" autoCorrect="off" spellCheck={false}
      aria-label={label || (phoneOnly ? "شمارهٔ موبایل" : "ایمیل یا شمارهٔ موبایل")}
      placeholder={placeholder || (phoneOnly ? "شمارهٔ موبایل" : "ایمیل یا شمارهٔ موبایل")}/>
  </div>;
}
