import React from "react";
import { Link } from "react-router-dom";
import { api, AgentMode } from "../api";
import { Icon } from "./Icon";
import { Sheet } from "./Sheet";

/** Engines for people who bought credit. Everyone sees them; the others get the purchase message when they choose one. */
export const isPaidEngine = (mode?: string | null) => mode === "pro" || mode === "claude";

let paid: boolean | null = null;                       // "yes" is kept; "no" is asked again (they may have just bought)
export async function hasPaid(): Promise<boolean> {
  if (paid) return true;
  try { paid = (await api.creditsMe()).paid !== false; } catch { return true; }        // unknown: the server decides when the message is sent
  return paid;
}

export function usePaid(): boolean {
  const [value, setValue] = React.useState(paid !== false);
  React.useEffect(() => { let live = true; void hasPaid().then(answer => { if (live) setValue(answer); }); return () => { live = false; }; }, []);
  return value;
}

export function Paywall({ engine, onClose }: { engine: AgentMode | null; onClose: () => void }) {
  const name = engine === "claude" ? "Claude" : "Pro";
  return <Sheet open={engine !== null} onClose={onClose} label="خرید اشتراک">
    {engine ? <div className="confirm-delete paywall">
      <span className="paywall-icon" aria-hidden="true"><Icon name="crown" size={22}/></span>
      <h2>{`موتور ${name} ویژهٔ مشترکان است`}</h2>
      <p className="confirm-delete-what">برای استفاده از این موتور یک بستهٔ اعتبار بخرید. بلافاصله بعد از خرید فعال می‌شود.</p>
      <p className="field-hint">تا آن موقع می‌توانید با موتور Lite کار کنید.</p>
      <div className="confirm-delete-actions">
        <button type="button" className="btn btn-secondary" onClick={onClose}>فعلاً نه</button>
        <Link to="/credits" className="btn btn-primary" onClick={onClose}>خرید اشتراک</Link>
      </div>
    </div> : null}
  </Sheet>;
}
