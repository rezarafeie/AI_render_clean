import React from "react";
import { useTheme, setTheme } from "./theme";
import { DeviceSettings, InstallationSettings } from "./local/AppFeatures";
import { NavLink, useLocation } from "react-router-dom";
import { Icon, IconName } from "./components/Icon";
import { aiAdminRequest } from "./api";
import { useAuth } from "./auth/AuthContext";
import { isLocalDevelopment } from "./auth";
import { AgentSettings } from "./studio/AgentMode";
import { TranscriptionSettings } from "./settings/Transcription";
import { IntegrationsSettings } from "./settings/Integrations";
import { currentLang, setLang } from "./i18n/lang";
import { CreditsCard } from "./CreditsCard";
import { ProfileSettings } from "./settings/Profile";
import "./styles/settings-assistant.css";
const VoiceCloneSettings = React.lazy(() => import("./settings/VoiceClone").then(module => ({ default: module.VoiceCloneSettings })));
const CloudRenderSettings = React.lazy(() => import("./settings/CloudRender").then(module => ({ default: module.CloudRenderSettings })));

type Tool = { label: string; description: string; to: string; icon: IconName };
const groups: { title: string; hint: string; tools: Tool[] }[] = [
  { title: "Editing tools", hint: "Specialist editors. Your projects and data are unchanged.", tools: [
    { label: "Advanced reel editor", description: "Manual reel editing with plan review and timeline.", to: "/new", icon: "film" },
    { label: "Content creator", description: "Storyboards from a prompt, images or a product link.", to: "/content", icon: "wand" },
    { label: "Talking reels", description: "Talking-head analysis, captions and render settings.", to: "/talking", icon: "mic2" },
    { label: "Localization", description: "Persian dubbing, subtitles and voice for existing video.", to: "/localize", icon: "globe" },
    { label: "Effects", description: "Review and tune the effects the editor prefers.", to: "/my-effects", icon: "spark" },
    { label: "Motion library", description: "Preview every motion component, effect and shot recipe the editor can use.", to: "/motion-library", icon: "motion" },
  ] },
  { title: "Libraries", hint: "Reusable assets and learned looks.", tools: [
    { label: "Styles & fonts", description: "Approved visual styles and the font library.", to: "/style-library", icon: "captions" },
    { label: "Style learning", description: "Learn a style from reference videos.", to: "/style-learner", icon: "eye" },
    { label: "Media library", description: "Music, B-roll, sound effects and brand assets.", to: "/library", icon: "library" },
  ] },
];

type TabId = "general" | "assistant" | "connections" | "tools" | "admin";
const TABS: { id: TabId; label: string; hint: string; icon: IconName; admin?: boolean }[] = [
  { id: "general", label: "General", hint: "Language, appearance, your account and the app on this device.", icon: "user" },
  { id: "assistant", label: "Assistant & processing", hint: "How the assistant works, where speech and media are processed, storage and notifications.", icon: "wand" },
  { id: "connections", label: "Connections", hint: "Instagram, Google Drive and other connected services.", icon: "link" },
  { id: "tools", label: "Tools & libraries", hint: "Specialist editors and reusable assets.", icon: "library" },
  { id: "admin", label: "Administration", hint: "People, projects, AI models and cloud rendering.", icon: "settings", admin: true },
];
const isTab = (value: string): value is TabId => TABS.some(tab => tab.id === value);

export default function Settings() {
  const { user, authenticated, logout } = useAuth();
  const [admin, setAdmin] = React.useState(false);
  const theme = useTheme();
  const location = useLocation();
  React.useEffect(() => { aiAdminRequest<{ allowed: boolean }>("/access").then(r => setAdmin(r.allowed)).catch(() => setAdmin(false)); }, []);
  // The tab lives in the URL hash (#editing, #connections …) so a link such as /settings#integrations opens the right place and Back works.
  const wanted = location.hash.replace(/^#/, "");
  const tab: TabId = wanted === "integrations" ? "connections" : wanted === "editing" ? "assistant" : isTab(wanted) && (admin || wanted !== "admin") ? wanted : "general";
  const visible = TABS.filter(item => (!item.admin || admin) && (authenticated || item.id === "general" || item.id === "assistant" || item.id === "tools"));
  const current = TABS.find(item => item.id === tab) || TABS[0];
  const paneRef = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => { paneRef.current?.scrollIntoView({ block: "start", behavior: "auto" }); if (wanted === "integrations") document.getElementById("integrations")?.scrollIntoView({ block: "start" }); }, [tab, wanted]);

  return <div className="page set-page">
    <header className="page-header"><div><h1>Settings</h1><p>Everything in one place, grouped by what you are trying to do.</p></div></header>
    <div className="set-layout">
      <nav className="set-nav" aria-label="Settings sections">
        {visible.map(item => <NavLink key={item.id} to={{ pathname: "/settings", hash: `#${item.id}` }} replace className="set-nav-item" aria-current={tab === item.id ? "page" : undefined}>
          <Icon name={item.icon} size={17}/><span>{item.label}</span></NavLink>)}
      </nav>
      <div className="set-pane" ref={paneRef}>
        <div className="set-pane-head"><h2>{current.label}</h2><p>{current.hint}</p></div>

        {tab === "general" ? <>
          <section className="set-section" aria-labelledby="set-language">
            <h2 id="set-language">Language</h2>
            <div className="set-controls"><div className="set-control"><span><b>Interface language</b><small>Persian also switches the whole app to right-to-left.</small></span>
              <div className="segmented" role="group" aria-label="Language">
                <button aria-pressed={currentLang() === "en"} onClick={() => setLang("en")}>English</button>
                <button aria-pressed={currentLang() === "fa"} onClick={() => setLang("fa")} data-no-translate>فارسی</button>
              </div></div></div>
          </section>
          {authenticated ? <section className="set-section" aria-labelledby="set-tutorial">
            <h2 id="set-tutorial">Tutorial</h2>
            <div className="set-controls"><div className="set-control"><span><b>Make a video step by step</b><small>The guided start for new users: choose a video type, add your material, connect Telegram and make it.</small></span>
              <NavLink className="btn btn-sm btn-secondary" to="/studio?guide=1"><Icon name="spark" size={15}/>Show the tutorial</NavLink></div></div>
          </section> : null}
          <section className="set-section" aria-labelledby="set-appearance">
            <h2 id="set-appearance">Appearance</h2>
            <div className="set-controls"><div className="set-control"><span><b>Theme</b><small>System follows your device automatically.</small></span>
              <div className="segmented" role="group" aria-label="Theme">
                <button aria-pressed={theme === "system"} onClick={() => setTheme("system")}>System</button>
                <button aria-pressed={theme === "dark"} onClick={() => setTheme("dark")}><Icon name="moon" size={14}/> Dark</button>
                <button aria-pressed={theme === "light"} onClick={() => setTheme("light")}><Icon name="sun" size={14}/> Light</button>
              </div></div></div>
          </section>
          {authenticated && !isLocalDevelopment ? <>
            <ProfileSettings/>
            <section className="set-section" aria-labelledby="set-account">
              <h2 id="set-account">Account</h2>
              <div className="set-controls"><div className="set-control"><span><b>Session</b><small>Sign out of this device.</small></span>
                <button className="btn btn-sm btn-secondary" onClick={() => void logout()}><Icon name="logout" size={15}/>Log out</button></div>
                <CreditsCard/></div>
            </section>
          </> : authenticated ? <section className="set-section" aria-labelledby="set-account">
            <h2 id="set-account">Account</h2>
            <div className="set-controls"><div className="set-control"><span><b data-no-translate>{user?.name || "Editor"}</b><small>Local workspace</small></span></div></div>
          </section> : null}
          <InstallationSettings/>
        </> : null}

        {tab === "assistant" ? <>
          {authenticated ? <AgentSettings/> : null}
          {authenticated ? <TranscriptionSettings/> : null}
          {authenticated ? <React.Suspense fallback={null}><VoiceCloneSettings/></React.Suspense> : null}
          <DeviceSettings/>
        </> : null}

        {tab === "connections" && authenticated ? <>
          <IntegrationsSettings/>
          <section className="set-section" aria-labelledby="set-telegram">
            <h2 id="set-telegram">Telegram</h2>
            <div className="set-controls"><div className="set-control">
              <span><b>EditorGPT bot</b><small>Connect your account and use Studio from Telegram.</small></span>
              <NavLink className="btn btn-sm btn-secondary" to="/telegram/link">Manage connection</NavLink>
            </div></div>
          </section>
        </> : null}

        {tab === "tools" ? <>
          {groups.map((group, index) => <section className="set-section" key={group.title} aria-labelledby={`set-g${index}`}>
            <h2 id={`set-g${index}`}>{group.title}</h2><p className="set-hint">{group.hint}</p>
            <div className="set-grid">{group.tools.map(tool => <NavLink key={tool.to} className="set-tile" to={tool.to}><span className="set-tile-icon"><Icon name={tool.icon} size={18}/></span><span className="set-tile-text"><b>{tool.label}</b><small>{tool.description}</small></span></NavLink>)}</div>
          </section>)}
        </> : null}

        {tab === "admin" && admin ? <>
          <section className="set-section" aria-labelledby="set-admin"><h2 id="set-admin">People &amp; projects</h2>
            <div className="set-grid">
              <NavLink className="set-tile" to="/settings/users"><span className="set-tile-icon"><Icon name="user" size={18}/></span><span className="set-tile-text"><b>Users &amp; projects</b><small>Every user with their chats, projects, renders and files, in full detail.</small></span></NavLink>
              <NavLink className="set-tile" to="/settings/pro-runs"><span className="set-tile-icon"><Icon name="advanced" size={18}/></span><span className="set-tile-text"><b>اجراهای Pro</b><small>هزینه، وضعیت و لاگ کامل کار عامل در هر اجرا.</small></span></NavLink>
              <NavLink className="set-tile" to="/settings/ai"><span className="set-tile-icon"><Icon name="settings" size={18}/></span><span className="set-tile-text"><b>AI models &amp; logs</b><small>Routing, priorities and request history.</small></span></NavLink>
            </div></section>
          <details className="set-details set-collapsible">
            <summary><span><b>Cloud rendering</b><small>Budgets, limits and the execution environment.</small></span><Icon name="chevron" size={16}/></summary>
            <div className="set-detail-body"><React.Suspense fallback={<p className="set-hint">Loading render administration…</p>}><CloudRenderSettings/></React.Suspense></div>
          </details>
        </> : null}
      </div>
    </div>
  </div>;
}
