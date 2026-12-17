import { lazy, Suspense, useState, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import {
  Activity,
  ArrowUpRight,
  AudioLines,
  ChevronRight,
  CircleHelp,
  Clapperboard,
  Disc3,
  FolderOpen,
  Image as ImageIcon,
  LayoutDashboard,
  LogOut,
  Menu,
  Mic2,
  Music,
  PanelLeftClose,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Users,
  X,
} from "lucide-react";
import { api, useStudio, type Me, type Workspace } from "./api";
import { Button, ErrorNotice } from "./components/ui";
import "./styles.css";
const Albums = lazy(() => import('./pages/Albums'));
const ModelInputs = lazy(() => import('./pages/ModelInputs'));
const CreativeSetup = lazy(() => import('./pages/CreativeSetup'));
const CreateDocumentary = lazy(() => import('./pages/CreateDocumentary'));
const CreateShortFilm = lazy(() => import('./pages/CreateShortFilm'));
const CreateConcert = lazy(() => import('./pages/CreateConcert'));
const CreateAudio = lazy(() => import('./pages/CreateAudio'));
const Lyrics = lazy(() => import("./pages/Lyrics"));
const LyricsDetail = lazy(() =>
  import("./pages/Lyrics").then((m) => ({ default: m.LyricsDetail })),
);
const SongWorkflow = lazy(() => import('./pages/SongWorkflow'));
const ReferenceLibrary = lazy(() => import('./pages/ReferenceLibrary'));
const Songs = lazy(() => import("./pages/Songs"));
const SongDetail = lazy(() =>
  import("./pages/Songs").then((m) => ({ default: m.SongDetail })),
);
const Providers = lazy(() =>
  import("./pages/Songs").then((m) => ({ default: m.Providers })),
);
const Dashboard = lazy(() => import("./pages/Dashboard"));
const IdentityPage = lazy(() => import("./pages/Identity"));
const YouTube = lazy(() => import("./pages/YouTube"));
const Publishing = lazy(() => import("./pages/Publishing"));
const Finishing = lazy(() => import("./pages/Finishing"));
const Media = lazy(() => import("./pages/Media"));
const Editor = lazy(() => import("./pages/Editor"));
const Direction = lazy(() => import("./pages/Direction"));
const Productions = lazy(() => import("./pages/Productions"));
const ProductionDetail = lazy(() =>
  import("./pages/Productions").then((m) => ({ default: m.ProductionDetail })),
);
const Performers = lazy(() => import("./pages/Performers"));
const Images = lazy(() => import("./pages/Images"));
const Jobs = lazy(() => import("./pages/Jobs"));
const Assets = lazy(() => import("./pages/Assets"));
const Account = lazy(() => import("./pages/Account"));
const Prompts = lazy(() => import("./pages/Prompts"));
const Roadmap = lazy(() => import("./pages/Roadmap"));
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 10000, retry: 1, refetchOnWindowFocus: false },
  },
});
function Login() {
  const [value, setValue] = useState("");
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const config = useQuery({
    queryKey: ["auth-config"],
    queryFn: () =>
      api<{ local_login: boolean; google_enabled: boolean }>("/auth/config"),
    retry: false,
  });
  return (
    <main className="login">
      <div className="login-card">
        <div className="brand-icon">
          <AudioLines />
        </div>
        <div className="eyebrow">YOUR CREATIVE CONTROL ROOM</div>
        <h1>Welcome to the studio.</h1>
        <p>Sign in to your private creative workspace.</p>
        {config.data?.google_enabled ? (
          <a
            className="button button-outline full"
            href="/api/v1/auth/google/start"
          >
            Continue with Google
          </a>
        ) : (
          <>
            <Button variant="outline" className="full" disabled>
              Continue with Google
            </Button>
            <small>Google sign-in requires backend OAuth configuration.</small>
          </>
        )}
        {config.data?.local_login && (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              setBusy(true);
              try {
                await api("/auth/local", {
                  method: "POST",
                  body: JSON.stringify({ token: value }),
                });
                useStudio.getState().setExpired(false);
                queryClient.clear();
              } catch (err) {
                setError(err);
              } finally {
                setBusy(false);
              }
            }}
          >
            <small>LOCAL DEVELOPMENT SIGN-IN</small>
            <label>
              Studio access token
              <input
                type="password"
                autoComplete="current-password"
                required
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
            </label>
            <Button disabled={busy}>
              {busy ? "Connecting…" : "Open workspace"}
              <ArrowUpRight size={16} />
            </Button>
            <small>
              Use MUSICSTUDIO_API_TOKEN from .env. A revocable HttpOnly session
              is created; the access token is not stored in the browser.
            </small>
          </form>
        )}
        <ErrorNotice error={error} />
      </div>
    </main>
  );
}
function App() {
  const { workspace, setWorkspace, setCsrf, sessionExpired } = useStudio();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => api<Me>("/auth/me"),
    retry: false,
    staleTime: 0,
    refetchInterval: 60000,
  });
  const spaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: () => api<Workspace[]>("/workspaces"),
    enabled: !!me.data && !sessionExpired,
  });
  useEffect(() => {
    if (me.data) setCsrf(me.data.csrf_token);
  }, [me.data, setCsrf]);
  useEffect(() => {
    if (spaces.data?.length && !spaces.data.some((s) => s.id === workspace))
      setWorkspace(spaces.data[0].id);
  }, [spaces.data, workspace, setWorkspace]);
  const [mobile, setMobile] = useState(false);
  if (me.isPending)
    return (
      <div className="loading" role="status">
        Checking your session…
      </div>
    );
  if (!me.data || sessionExpired) return <Login />;
  if (!workspace || !spaces.data)
    return (
      <div className="loading" role="status">
        Opening your workspace…
      </div>
    );
  return (
    <div className="app">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <aside className={mobile ? "sidebar mobile-open" : "sidebar"}>
        <NavLink to="/" className="brand">
          <div className="brand-icon">
            <AudioLines size={23} />
          </div>
          <span>
            musicstudio
            <span className="brand-caption">CREATE SOMETHING ORIGINAL</span>
          </span>
        </NavLink>
        <button
          className="mobile-close"
          aria-label="Close navigation"
          onClick={() => setMobile(false)}
        >
          <X />
        </button>
        <div className="workspace-label">
          <span className="workspace-avatar">S</span>
          <label className="workspace-select">
            Workspace
            <select
              aria-label="Current workspace"
              value={workspace}
              onChange={async (e) => {
                const next = e.target.value;
                await queryClient.cancelQueries();
                queryClient.clear();
                setWorkspace(next);
              }}
            >
              {spaces.data.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="nav-label">WORKSPACE</div>
        <nav onClick={() => setMobile(false)}>
          {[
            ["/", "Overview", LayoutDashboard],
            ["/artists", "Artists", Mic2],
            ["/bands", "Bands", Users],
            ["/images", "Images", ImageIcon],
            ["/reference-library", "Reference Library", Search],
            ["/productions", "Productions", Clapperboard],
            ["/assets", "Media library", FolderOpen],
            ["/jobs", "Job monitor", Activity],
            ["/model-inputs", "Model inputs", FolderOpen],
            ["/albums", "Albums", Disc3],
            ["/create-audio", "Create audio", Disc3],
            ["/create-song", "Create song", Sparkles],
            ["/create-documentary", "Create documentary", Clapperboard],
            ["/create-short-film", "Create short film", Users],
            ["/create-concert", "Create concert", Music],
            ["/song-workflow", "Production studio", Activity],
            ["/account", "Users & workspace", ShieldCheck],
            ["/prompts", "Creative instructions", Sparkles],
          ].map(([url, label, Icon]) => {
            const I = Icon as typeof Users;
            return (
              <NavLink
                end
                to={url as string}
                key={url as string}
                className={({ isActive }) =>
                  isActive ? "nav-item active" : "nav-item"
                }
              >
                <I size={18} />
                {label as string}
                {url === "/jobs" && <span className="nav-tag">LIVE</span>}
              </NavLink>
            );
          })}
        </nav>
        <div className="nav-label">PRODUCTION SUITE</div>
        <NavLink className="nav-item" to="/roadmap">
          <Clapperboard size={18} />
          Production roadmap
          <ChevronRight size={14} />
        </NavLink>
        <NavLink
          className="nav-item"
          to="/lyrics"
          onClick={() => setMobile(false)}
        >
          <Mic2 size={18} /> Lyrics studio
        </NavLink>
        <NavLink
          className="nav-item"
          to="/songs"
          onClick={() => setMobile(false)}
        >
          <Disc3 size={18} /> Song library
        </NavLink>
        <NavLink
          className="nav-item"
          to="/providers"
          onClick={() => setMobile(false)}
        >
          <Settings2 size={18} /> Providers
        </NavLink>
        <NavLink
          className="nav-item"
          to="/productions"
          onClick={() => setMobile(false)}
        >
          <Clapperboard size={18} /> Media & editing
        </NavLink>
        <NavLink
          className="nav-item"
          to="/youtube"
          onClick={() => setMobile(false)}
        >
          <Clapperboard size={18} /> YouTube channels
        </NavLink>
        <div className="sidebar-bottom">
          <div className="local-card">
            <span className="status-dot" />
            LOCAL-FIRST STUDIO
            <p>
              Your ideas. Your workspace.
              <br />
              Paid operations require approval.
            </p>
          </div>
          <NavLink className="nav-item" to="/roadmap">
            <Settings2 size={18} />
            Setup & roadmap
          </NavLink>
          <button
            className="nav-item"
            onClick={() => {
              api("/auth/logout", { method: "POST" }).finally(() => {
                queryClient.clear();
                useStudio.getState().setWorkspace("");
                useStudio.getState().setExpired(true);
              });
            }}
          >
            <LogOut size={18} />
            Lock workspace
          </button>
          <div className="profile">
            <span className="user-avatar">P</span>
            <div>
              {me.data.display_name}
              <small>{spaces.data.find((s) => s.id === workspace)?.role}</small>
            </div>
            <PanelLeftClose size={16} />
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <button
            className="mobile-menu"
            aria-label="Open navigation"
            onClick={() => setMobile(true)}
          >
            <Menu />
          </button>
          <span className="breadcrumb">
            Workspace <ChevronRight size={12} />{" "}
            <strong>Music Video Studio</strong>
          </span>
          <div className="topbar-right">
            <span className="environment">
              <span className="status-dot" />
              Local environment
            </span>
            <NavLink to="/roadmap" aria-label="Studio help">
              <CircleHelp size={18} />
            </NavLink>
            <span className="user-avatar small">P</span>
          </div>
        </header>
        <main id="main" key={workspace}>
          <Suspense
            fallback={
              <div role="status" className="loading">
                Opening workspace…
              </div>
            }
          >
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/artists" element={<Performers mode="artists" />} />
              <Route path="/bands" element={<Performers mode="bands" />} />
              <Route path="/images" element={<Images />} />
              <Route path="/performers" element={<Performers mode="all" />} />
              <Route
                path="/performers/:performerId"
                element={<IdentityPage />}
              />
              <Route path="/create-audio" element={<CreateAudio />} />
              <Route path="/create-song" element={<CreativeSetup />} />
              <Route path="/create-documentary" element={<CreateDocumentary />} />
              <Route path="/create-short-film" element={<CreateShortFilm />} />
              <Route path="/create-concert" element={<CreateConcert />} />
              <Route path="/lyrics" element={<Lyrics />} />
              <Route path="/lyrics/:documentId" element={<LyricsDetail />} />
              <Route path="/song-workflow" element={<SongWorkflow />} />
              <Route path="/songs" element={<Songs />} />
              <Route path="/songs/:songId" element={<SongDetail />} />
              <Route path="/providers" element={<Providers />} />
              <Route path="/model-inputs" element={<ModelInputs />} />
              <Route path="/albums" element={<Albums />} />
              <Route path="/productions" element={<Productions />} />
              <Route path="/youtube" element={<YouTube />} />
              <Route
                path="/productions/:productionId/publishing"
                element={<Publishing />}
              />
              <Route
                path="/productions/:productionId/finishing"
                element={<Finishing />}
              />
              <Route
                path="/productions/:productionId/media"
                element={<Media />}
              />
              <Route
                path="/productions/:productionId/editor"
                element={<Editor />}
              />
              <Route
                path="/productions/:productionId/direction"
                element={<Direction />}
              />
              <Route
                path="/productions/:productionId"
                element={<ProductionDetail />}
              />
              <Route path="/reference-library" element={<ReferenceLibrary />} />
              <Route path="/assets" element={<Assets />} />
              <Route path="/jobs" element={<Jobs />} />
              <Route path="/roadmap" element={<Roadmap />} />
              <Route path="/account" element={<Account />} />
              <Route path="/prompts" element={<Prompts />} />
              <Route
                path="*"
                element={
                  <div className="empty">
                    <h1>Page not found</h1>
                    <NavLink to="/">Return to overview</NavLink>
                  </div>
                }
              />
            </Routes>
          </Suspense>
        </main>
        <footer>
          <span>
            <Sparkles size={12} /> AI MUSIC VIDEO STUDIO
          </span>
          <span>Foundation release · v0.1.0</span>
        </footer>
      </div>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={queryClient}>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </QueryClientProvider>,
);



