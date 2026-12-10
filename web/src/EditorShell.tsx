import React from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, StudioConversation } from "./api";
import hermesApi from "./services/hermesApi";
import { chatHomePath } from "./chatHome";
import { peekCache, writeCache } from "./pages/hermes/hermesCache";
import { prefetchChat } from "./studio/chatPrefetch";
import { Icon } from "./components/Icon";
import { AdminViewBanner } from "./components/AdminViewBanner";
import { InstaSwitch } from "./components/InstaSwitch";
import { ConfirmDelete, DeleteTarget } from "./components/ConfirmDelete";
import { ProjectStatusDot } from "./components/ProjectStatusDot";
import { Resizer, usePanelWidth } from "./components/Resizer";
import { ShellContext, TopbarAction } from "./components/ShellContext";
import { useFocusTrap, useMediaQuery, useVisualViewportHeight } from "./components/hooks";
import { useAuth } from "./auth/AuthContext";
import { loadProfile, useProfile } from "./auth/profileStore";
import { isLocalDevelopment } from "./auth";
import { displayTitle, parseTime } from "./format";
import PaneSkeleton from "./components/PaneSkeleton";
import { preloadEditor, preloadHermes } from "./routeLoaders";
import "./styles/credits.css";

const SIDEBAR_BOUNDS = { min: 200, max: 420 };

/** The person's credit balance (weighted tokens); links to the usage and purchase page. Refreshed every minute and when a chat finishes work. */
function shortCredits(value: number): string {
  const n = Math.abs(value), sign = value < 0 ? "-" : "";
  if (n >= 1_000_000) return sign + (Math.round(n / 100_000) / 10).toLocaleString("fa-IR") + " میلیون";
  if (n >= 10_000) return sign + Math.round(n / 1000).toLocaleString("fa-IR") + " هزار";
  return sign + Math.round(n).toLocaleString("fa-IR");
}
/** The person's credit balance (weighted tokens). Shown on hover over the account name; refreshed every minute and on route change. */
function useCredits(enabled: boolean) {
  const [state, setState] = React.useState<{ balance: number; unlimited: boolean; exhausted: boolean; initial_grant: number } | null>(null);
  const location = useLocation();
  React.useEffect(() => {
    if (!enabled) return;
    let live = true;
    const load = () => { void api.creditsMe().then(value => { if (live) setState(value); }).catch(() => {}); };
    load();
    const timer = window.setInterval(load, 60000);
    window.addEventListener("credits:refresh", load);
    return () => { live = false; window.clearInterval(timer); window.removeEventListener("credits:refresh", load); };
  }, [enabled, location.pathname]);
  return state;
}

// Kept so older screens that import { Icon } from "./EditorShell" keep working.
export { Icon } from "./components/Icon";
export type { IconName } from "./components/Icon";

type RouteKind = "studio" | "page" | "legacy" | "workspace";
function routeKind(pathname: string): RouteKind {
  if (pathname === "/" || pathname.startsWith("/studio")) return "studio";
  if (pathname === "/insta" || pathname.startsWith("/insta/")) return "workspace";   // laid out like the Studio chat: a page column and a side panel
  if (/^\/(projects|templates|settings|motion-library|guide)(\/|$)/.test(pathname) && !pathname.startsWith("/settings/ai")) return "page";
  return "legacy";
}
const ROUTE_TITLES: Record<string, string> = { "/projects": "Projects", "/templates": "Templates", "/settings": "Settings", "/motion-library": "Motion library" };

export default function EditorShell() {
  const { authenticated, user, openAuth, logout } = useAuth();
  const profile = useProfile();
  React.useEffect(() => { if (authenticated && !isLocalDevelopment) void loadProfile(); }, [authenticated]);
  const credits = useCredits(authenticated && !isLocalDevelopment);
  const location = useLocation();
  const navigate = useNavigate();
  const isMobile = useMediaQuery("(max-width: 820px)");
  const [collapsed, setCollapsed] = React.useState(() => { try { return localStorage.getItem("editorgpt.sidebar") === "collapsed"; } catch { return false; } });
  const [drawer, setDrawer] = React.useState(false);
  const [searching, setSearching] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [conversations, setConversations] = React.useState<StudioConversation[]>(() => (peekCache("studio-chats") as any) || []);   // the last list seen paints first
  const [hermesChats, setHermesChats] = React.useState<{ id: string; title: string; updated_at: string }[]>(() => {
    // HermesHome caches the raw answer ({chats: [...]}) under "chats": a non-array here crashed every Instagram page opened after it ("d is not iterable").
    const cached = peekCache("sidebar-chats") as any;
    return Array.isArray(cached) ? cached : [];
  });
  const [pageTitle, setPageTitle] = React.useState("");
  const [topbarAction, setTopbarAction] = React.useState<TopbarAction | null>(null);
  const sidebarRef = React.useRef<HTMLElement>(null);
  const [sidebarWidth, setSidebarWidth] = usePanelWidth("editorgpt.sidebar.width", SIDEBAR_BOUNDS);
  const [liveWidth, setLiveWidth] = React.useState<number | null>(null);
  const [resizing, setResizing] = React.useState(false);
  const searchRef = React.useRef<HTMLInputElement>(null);
  const kind = routeKind(location.pathname);

  useVisualViewportHeight();
  useFocusTrap(drawer && isMobile, sidebarRef);

  React.useEffect(() => { try { localStorage.setItem("editorgpt.sidebar", collapsed ? "collapsed" : "open"); } catch { /* storage unavailable */ } }, [collapsed]);

  const refreshChats = React.useCallback(() => {
    if (authenticated) void api.listStudioConversations().then(list => { writeCache("studio-chats", list); setConversations(list); }).catch(() => undefined);
    else setConversations([]);
  }, [authenticated]);
  // The list is also re-read when the tab or the menu comes back into view and every half minute, so a chat made or renamed elsewhere (another tab, the
  // studio's own events) is never missing for long.
  React.useEffect(() => {
    if (!authenticated) return;
    const visible = () => { if (document.visibilityState === "visible") refreshChats(); };
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("focus", visible);
    window.addEventListener("online", visible);
    const timer = window.setInterval(visible, 30000);
    return () => { document.removeEventListener("visibilitychange", visible); window.removeEventListener("focus", visible); window.removeEventListener("online", visible); window.clearInterval(timer); };
  }, [authenticated, refreshChats]);
  const hermesMode = routeKind(location.pathname) === "workspace";
  const refreshHermes = React.useCallback(() => {
    if (!authenticated || !hermesMode) return;
    void hermesApi.listChats().then((out: any) => { const list = Array.isArray(out?.chats) ? out.chats : Array.isArray(out) ? out : []; writeCache("sidebar-chats", list); setHermesChats(list); }).catch(() => undefined);
  }, [authenticated, hermesMode]);
  React.useEffect(() => { refreshHermes(); }, [refreshHermes, location.pathname]);
  React.useEffect(() => { window.addEventListener("hermes:chats-updated", refreshHermes); return () => window.removeEventListener("hermes:chats-updated", refreshHermes); }, [refreshHermes]);
  React.useEffect(() => {   // both apps are fetched in the background, so the switch between them is instant
    if (!authenticated) return;
    const run = () => { void preloadHermes(); void preloadEditor(); };
    const idle = (window as any).requestIdleCallback as undefined | ((cb: () => void, opts?: object) => number);
    const id = idle ? idle(run, { timeout: 3000 }) : window.setTimeout(run, 1200);
    return () => { if (idle) (window as any).cancelIdleCallback?.(id); else window.clearTimeout(id); };
  }, [authenticated]);
  React.useEffect(() => {     // the newest chats are the likeliest next stop: have them ready
    if (!authenticated || hermesMode || !conversations.length) return;
    const newest = [...conversations].sort((a, b) => parseTime(b.updated_at) - parseTime(a.updated_at)).slice(0, 3).map(item => item.id);
    const timer = window.setTimeout(() => { newest.forEach((id, index) => window.setTimeout(() => void prefetchChat(id), index * 700)); }, 1500);
    return () => window.clearTimeout(timer);
  }, [authenticated, hermesMode, conversations.length]);
  React.useEffect(() => { setDrawer(false); }, [location.pathname]);
  React.useEffect(() => { refreshChats(); }, [refreshChats, location.pathname]);
  React.useEffect(() => {
    const open = () => { setDrawer(true); refreshChats(); };
    window.addEventListener("editorgpt:open-nav", open);
    window.addEventListener("editorgpt:conversations-updated", refreshChats);
    return () => { window.removeEventListener("editorgpt:open-nav", open); window.removeEventListener("editorgpt:conversations-updated", refreshChats); };
  }, [refreshChats]);
  React.useEffect(() => {
    if (!drawer) return;
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") setDrawer(false); };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [drawer]);
  React.useEffect(() => { if (!isMobile) setDrawer(false); }, [isMobile]);
  React.useEffect(() => { if (searching) searchRef.current?.focus(); }, [searching]);

  const shellValue = React.useMemo(() => ({ openNav: () => setDrawer(true), setTitle: setPageTitle, setAction: setTopbarAction }), []);
  const visible = React.useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return [...conversations].sort((a, b) => parseTime(b.updated_at) - parseTime(a.updated_at)).filter(item => !needle || (item.title || "").toLocaleLowerCase().includes(needle));
  }, [conversations, query]);

  const visibleHermes = React.useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return [...hermesChats].sort((a, b) => parseTime(b.updated_at) - parseTime(a.updated_at)).filter(item => !needle || (item.title || "").toLocaleLowerCase().includes(needle));
  }, [hermesChats, query]);

  const [deleting, setDeleting] = React.useState<DeleteTarget | null>(null);
  const askDelete = (chat: { id: string; title: string }) => setDeleting({
    title: "Delete this chat?", what: displayTitle(chat.title, 80),
    detail: hermesMode ? "The chat is removed. Ideas and videos made from it stay." : "Its messages, uploads and projects are removed with it, and so are the videos made in it. This cannot be undone.",
    run: async () => {
      if (hermesMode) { await hermesApi.deleteChat(chat.id); refreshHermes(); }
      else { await api.deleteStudioConversation(chat.id); refreshChats(); window.dispatchEvent(new Event("editorgpt:conversations-updated")); }
      if (location.pathname.endsWith(`/${chat.id}`)) navigate(hermesMode ? "/insta" : "/studio", { replace: true });
    },
  });
  const startSearch = () => { if (collapsed && !isMobile) setCollapsed(false); setSearching(true); };
  const rail = collapsed && !isMobile;
  const tip = (label: string) => rail ? { "data-tip": label, className: "nav-item rail-tip" } : { className: "nav-item" };
  const chatHome = chatHomePath(location.pathname);
  const topTitle = ROUTE_TITLES[location.pathname] || pageTitle || (routeKind(location.pathname) === "workspace" ? "InstaGPT" : "EditorGPT");
  const initial = user?.name?.trim()?.[0]?.toUpperCase();
  const settingsActive = /^\/(settings|new|my-effects|library|style-library|style-learner|fonts|hermes|content|localize|talking)/.test(location.pathname);

  // ?embed=1: the page alone, without the sidebar, top bar or bottom tabs (the manual editor shows the project's chat in a side panel this way)
  if (new URLSearchParams(location.search).get("embed") === "1") return <ShellContext.Provider value={shellValue}>
    <div className="app app-embed" data-bare><main id="main-content" className="main" data-route={kind} tabIndex={-1}>
      <React.Suspense fallback={<PaneSkeleton/>}><Outlet/></React.Suspense></main></div>
  </ShellContext.Provider>;
  return <ShellContext.Provider value={shellValue}>
    <div className="app" data-collapsed={collapsed || undefined} data-resizing={resizing || undefined}
      style={!collapsed && !isMobile && (liveWidth ?? sidebarWidth) ? { ["--sb" as string]: `${liveWidth ?? sidebarWidth}px` } : undefined} data-bare={kind === "studio" || undefined} data-hide-bottom-nav={/^\/studio\/[^/]+/.test(location.pathname) || undefined}>
      <a className="skip-link" href="#main-content">Skip to content</a>

      <aside ref={sidebarRef} className="sidebar" data-open={drawer || undefined} aria-label="Main navigation" tabIndex={-1}>
        <div className="sb-head">
          <NavLink to={hermesMode ? "/insta" : "/studio"} className="brand" aria-label={hermesMode ? "InstaGPT home" : "EditorGPT home"}><span className="brand-mark"><Icon name="spark" size={18}/></span><span className="brand-name">{hermesMode ? "InstaGPT" : "EditorGPT"}</span></NavLink>
          <button className="icon-btn sb-collapse rail-tip" data-tip={collapsed ? "Open sidebar" : "Close sidebar"} onClick={() => setCollapsed(value => !value)} aria-label={collapsed ? "Open sidebar" : "Close sidebar"} aria-expanded={!collapsed}><Icon name="panel" size={19}/></button>
          {isMobile ? <button className="icon-btn" onClick={() => setDrawer(false)} aria-label="Close navigation"><Icon name="close" size={19}/></button> : null}
        </div>

        <nav className="sb-nav" aria-label="Primary">
          {hermesMode ? <>
            <NavLink to="/studio" {...tip("Switch to EditorGPT")} aria-label="Switch to EditorGPT" onPointerEnter={() => void preloadEditor()}><Icon name="video"/><span>EditorGPT</span></NavLink>
            <NavLink to="/insta" end {...tip("New chat")} aria-label="New chat"><Icon name="edit"/><span>New chat</span></NavLink>
            <button type="button" {...tip("Search chats")} aria-label="Search chats" onClick={startSearch}><Icon name="search"/><span>Search chats</span></button>
            <NavLink to="/insta/overview" {...tip("My page")}><Icon name="user"/><span>پیج من</span></NavLink>
            <NavLink to="/insta/content" {...tip("Content")}><Icon name="film"/><span>Content</span></NavLink>
            <NavLink to="/insta/analytics" {...tip("Analytics")}><Icon name="list"/><span>Analytics</span></NavLink>
            <NavLink to="/scheduled" {...tip("Scheduled tasks")}><Icon name="clock"/><span>Scheduled tasks</span></NavLink>
          </> : <>
          <NavLink to="/insta" {...tip("Switch to InstaGPT")} aria-label="Switch to InstaGPT" onPointerEnter={() => void preloadHermes()}><Icon name="instagram"/><span>InstaGPT</span></NavLink>
          <NavLink to="/studio" end {...tip("New edit")} aria-label="New edit"><Icon name="edit"/><span>New edit</span></NavLink>
          <button type="button" {...tip("Search chats")} aria-label="Search chats" onClick={startSearch}><Icon name="search"/><span>Search chats</span></button>
          <NavLink to="/projects" {...tip("Projects")}><Icon name="projects"/><span>Projects</span></NavLink>
          <NavLink to="/panel" {...tip("Create panel")}><Icon name="grid"/><span>Create panel</span></NavLink>
          <NavLink to="/guide" {...tip("Which engine?")}><Icon name="spark"/><span>Which engine?</span></NavLink>
          <NavLink to="/scheduled" {...tip("Scheduled tasks")}><Icon name="clock"/><span>Scheduled tasks</span></NavLink>
          </>}
        </nav>

        <section className="sb-history" aria-label="Chat history">
          {authenticated ? <>
            <div className="sb-section-title">Recent</div>
            {searching ? <div className="sb-search"><input ref={searchRef} className="input" type="search" value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { setSearching(false); setQuery(""); } }} placeholder="Search chats" aria-label="Search chats"/></div> : null}
            <div className="sb-list">
              {(hermesMode ? visibleHermes : visible).map(chat => <div key={chat.id} className="sb-chat-row">
                <NavLink to={hermesMode ? `/insta/chat/${chat.id}` : `/studio/${chat.id}`} className="sb-chat" title={chat.title}
                  onPointerEnter={hermesMode ? undefined : () => void prefetchChat(chat.id)} onTouchStart={hermesMode ? undefined : () => void prefetchChat(chat.id)} onFocus={hermesMode ? undefined : () => void prefetchChat(chat.id)}>{displayTitle(chat.title, 48)}</NavLink>
                <button type="button" className="icon-btn trash-btn sb-chat-del" aria-label={`Delete chat: ${displayTitle(chat.title, 48)}`} data-tip="Delete" onClick={() => askDelete(chat)}><Icon name="trash" size={16}/></button>
              </div>)}
              {!(hermesMode ? visibleHermes : visible).length ? <p className="sb-empty">{query ? "No chats match your search." : "Your chats will appear here."}</p> : null}
            </div>
          </> : <div className="sb-guest">
            <p>Log in to save your chats and keep projects in sync.</p>
            <button className="btn btn-sm" onClick={() => { setDrawer(false); openAuth("login"); }}>Log in</button>
            <button className="btn btn-sm btn-secondary" onClick={() => { setDrawer(false); openAuth("signup"); }}>Sign up</button>
          </div>}
        </section>
        <div className="sb-spacer"/>

        <div className="sb-foot">
          <div className="sb-settings-row">
            {hermesMode ? <NavLink to="/settings" {...tip("Settings")}><Icon name="settings"/><span>Settings</span></NavLink> : <NavLink to="/settings" {...tip("Settings")} aria-current={settingsActive ? "page" : undefined}><Icon name="settings"/><span>Settings</span></NavLink>}
            {credits ? <NavLink to="/credits" className="credits-pill" data-low={credits.exhausted || undefined} title="اعتبار و مصرف" aria-label="اعتبار"><Icon name="wallet" size={14}/><b>{credits.unlimited ? "∞" : shortCredits(credits.balance)}</b></NavLink> : null}
          </div>
          {authenticated ? <div className="account">
            <span className="avatar" aria-hidden="true">{profile?.image ? <img className="avatar-img" src={profile.image} alt="" draggable={false}/> : (initial || <Icon name="user" size={16}/>)}</span>
            <span className="account-copy"><b>{user?.name || "Editor"}</b><small>{isLocalDevelopment ? "Local workspace" : user?.email}</small></span>
            {!isLocalDevelopment ? <button className="icon-btn account-out" onClick={() => void logout()} aria-label="Log out" data-tip="Log out" data-tip-pos="top"><Icon name="logout" size={18}/></button> : null}
          </div> : null}
        </div>
        {!rail && !isMobile ? <Resizer panel={sidebarRef} edge="end" bounds={() => SIDEBAR_BOUNDS} width={liveWidth ?? sidebarWidth} label="عرض نوار کناری"
          onResize={setLiveWidth} onDragState={setResizing} onCommit={value => { setSidebarWidth(value); setLiveWidth(null); }}/> : null}
      </aside>

      <ConfirmDelete target={deleting} onClose={() => setDeleting(null)}/>
      {drawer && isMobile ? <button className="drawer-backdrop" onClick={() => setDrawer(false)} aria-label="Close navigation" tabIndex={-1}/> : null}

      <div className="content-col" {...(drawer && isMobile ? { inert: "" as unknown as boolean } : {})}>
        <header className="topbar">
          <button className="icon-btn icon-btn-lg" onClick={() => setDrawer(true)} aria-label="Open navigation" aria-expanded={drawer}><Icon name="menu"/></button>
          <div className="topbar-title">{topTitle}</div>
          {topbarAction?.status ? <ProjectStatusDot status={topbarAction.status}/> : null}
          {topbarAction ? <button className="icon-btn icon-btn-lg" onClick={topbarAction.onClick} aria-pressed={topbarAction.active} aria-label={topbarAction.active ? "Exit full screen" : "Full screen"}><Icon name={topbarAction.active ? "fullscreenExit" : "fullscreen"}/></button> : null}
          {kind !== "studio" || location.pathname === "/studio" || location.pathname === "/" ? (hermesMode
            ? <NavLink to="/studio" className="switch-btn" aria-label="Switch to EditorGPT" title="Switch to EditorGPT" onPointerEnter={() => void preloadEditor()} onTouchStart={() => void preloadEditor()}><Icon name="video" size={18}/></NavLink>
            : <InstaSwitch enabled={authenticated} onPointerEnter={() => void preloadHermes()}/>) : null}
          {chatHome ? <NavLink to={chatHome} className="icon-btn icon-btn-lg" aria-label={hermesMode ? "InstaGPT home" : "Studio home"}><Icon name="home"/></NavLink> : null}
        </header>
        <AdminViewBanner/>
        <main id="main-content" className={`main${kind === "legacy" ? " eg-legacy" : ""}`} data-route={kind} tabIndex={-1}>
          <React.Suspense fallback={<PaneSkeleton/>}>{kind === "legacy" ? <div className="legacy-frame"><Outlet/></div> : <Outlet/>}</React.Suspense>
        </main>
        <nav className="bottom-nav" aria-label="Mobile navigation" style={{ ["--tabs" as string]: 3 }}>
          {hermesMode ? <>
            <NavLink to="/insta" end><Icon name="edit"/><span>New chat</span></NavLink>
            <NavLink to="/insta/overview"><Icon name="user"/><span>پیج من</span></NavLink>
            <NavLink to="/insta/content"><Icon name="film"/><span>Content</span></NavLink>
            <NavLink to="/insta/analytics"><Icon name="list"/><span>Analytics</span></NavLink>
          </> : <>
            <NavLink to="/studio" end><Icon name="edit"/><span>New edit</span></NavLink>
            <NavLink to="/projects"><Icon name="projects"/><span>Projects</span></NavLink>
            <NavLink to="/scheduled"><Icon name="clock"/><span>Schedule</span></NavLink>
          </>}
        </nav>
      </div>
    </div>
  </ShellContext.Provider>;
}
