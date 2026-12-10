import React from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Icon } from "../components/Icon";
import { useAuth } from "./AuthContext";
import { DirectAuth } from "./DirectAuth";

/** Shared full-screen frame for every unauthenticated route. */
export function AuthFrame({ title, subtitle, children, bare }: { title: string; subtitle?: React.ReactNode; children: React.ReactNode; bare?: boolean }) {
  return <div className="auth-screen">
    <header className="auth-topbar">
      <Link to="/studio" className="brand" aria-label="EditorGPT home"><span className="brand-mark"><Icon name="spark" size={18}/></span><span className="brand-name">EditorGPT</span></Link>
    </header>
    <main className="auth-main" id="main-content">
      {bare ? children : <div className="auth-panel">
        <header className="auth-head"><h1>{title}</h1>{subtitle ? <p>{subtitle}</p> : null}</header>
        {children}
      </div>}
    </main>
  </div>;
}

export function AuthPage({ mode: _mode }: { mode: "login" | "signup" }) {
  const navigate = useNavigate();
  const location = useLocation();
  const { notifyChanged } = useAuth();
  const from = (location.state as { from?: string } | null)?.from || "/studio";
  const done = () => { notifyChanged(); navigate(from, { replace: true }); };
  // One page for both: the account is looked up first, so signing in and signing up are the same door.
  return <AuthFrame title="ورود" bare><DirectAuth onDone={done}/></AuthFrame>;
}
