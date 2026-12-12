import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  ArrowDownToLine,
  ArrowRight,
  ArrowUpRight,
  AudioLines,
  Check,
  CheckCircle2,
  Clapperboard,
  FolderOpen,
  Layers3,
  Plus,
  Users,
} from "lucide-react";
import { api, type Page, type Performer } from "../api";
import { ErrorNotice, PageHeading } from "../components/ui";
type Overview = {
  performers: number;
  assets: number;
  active_jobs: number;
  completed_jobs: number;
  paid_providers_enabled: boolean;
};
export default function Dashboard() {
  const summary = useQuery({
    queryKey: ["overview"],
    queryFn: () => api<Overview>("/overview"),
    refetchInterval: 5000,
  });
  const performers = useQuery({
    queryKey: ["performers", "recent"],
    queryFn: () => api<Page<Performer>>("/performers?limit=4"),
  });
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api<{ checks: Record<string, string> }>("/health/ready"),
    refetchInterval: 15000,
  });
  return (
    <>
      <PageHeading
        eyebrow="THE WORKSPACE"
        title="Your next great production starts here."
        description="One studio for your artists, sound, and cinematic stories."
        action={
          <Link to="/performers?create=1" className="button button-primary">
            <Plus size={17} />
            Create an artist
          </Link>
        }
      />
      <ErrorNotice error={summary.error || performers.error} />
      <section className="hero">
        <div className="hero-copy">
          <span className="pill">
            <span className="status-dot" />
            YOUR STUDIO IS TAKING SHAPE
          </span>
          <h2>
            Original artists.
            <br />
            Endless possibilities.
          </h2>
          <p>
            Build your artist library today. Bring the same identities to music
            videos, intimate sessions, and festival stages.
          </p>
          <Link to="/performers" className="button button-light">
            Meet your artists
            <ArrowUpRight size={17} />
          </Link>
          <Link to="/roadmap" className="hero-link">
            Explore the production roadmap
            <ArrowRight size={14} />
          </Link>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="orb orb-one" />
          <div className="orb orb-two" />
          <div className="orbit orbit-one" />
          <div className="orbit orbit-two" />
          <div className="orbit orbit-three" />
          <div className="art-grid" />
          <div className="art-wave">
            {Array.from({ length: 45 }, (_, i) => (
              <i
                key={i}
                style={{
                  height: `${14 + Math.abs(Math.sin(i * 0.71) * Math.cos(i * 0.19)) * 112}px`,
                }}
              />
            ))}
          </div>
          <div className="art-caption">
            <AudioLines size={16} />
            <span>A NEW WAVE OF ORIGINALS</span>
            <span className="caption-line" />
          </div>
          <span className="art-coordinate">STUDIO / 001</span>
        </div>
      </section>
      <section className="stats">
        {[
          [
            Users,
            "Artists & bands",
            summary.data?.performers,
            "Your creative identities",
          ],
          [
            FolderOpen,
            "Media assets",
            summary.data?.assets,
            "Safely stored & verified",
          ],
          [
            Layers3,
            "Active jobs",
            summary.data?.active_jobs,
            "Working in the background",
          ],
          [
            CheckCircle2,
            "Completed jobs",
            summary.data?.completed_jobs,
            "Ready for your review",
          ],
        ].map(([Icon, label, value, caption]) => {
          const I = Icon as typeof Users;
          return (
            <div className="stat" key={label as string}>
              <div className="stat-top">
                <span>{label as string}</span>
                <I size={17} />
              </div>
              <strong>{value === undefined ? "—" : String(value)}</strong>
              <small>{caption as string}</small>
            </div>
          );
        })}
      </section>
      <div className="dashboard-columns">
        <section className="panel">
          <div className="section-heading">
            <div>
              <h2>Your artist library</h2>
              <p>The people at the heart of every production.</p>
            </div>
            <Link to="/performers">
              View all
              <ArrowRight size={14} />
            </Link>
          </div>
          {performers.data?.items.length ? (
            <div className="recent-list">
              {performers.data.items.map((p, i) => (
                <Link to="/performers" className="recent-artist" key={p.id}>
                  <span className={`artist-avatar tone-${i % 4}`}>
                    {p.name.slice(0, 2).toUpperCase()}
                  </span>
                  <div>
                    <strong>{p.name}</strong>
                    <small>
                      {p.performer_type} ·{" "}
                      {p.languages.join(", ").toUpperCase()}
                    </small>
                  </div>
                  <span className="badge">
                    {p.status === "identity_approved"
                      ? "Identity approved"
                      : "Draft identity"}
                  </span>
                  <ArrowUpRight size={16} />
                </Link>
              ))}
            </div>
          ) : (
            <div className="empty-library">
              <div className="empty-icon">
                <Users size={26} />
              </div>
              <h3>Every story starts with an artist.</h3>
              <p>
                Create a solo performer, duo, or band.
                <br />
                Their identity is where your production begins.
              </p>
              <Link to="/performers?create=1" className="text-link">
                <Plus size={15} />
                Add your first artist
              </Link>
            </div>
          )}
        </section>
        <section className="panel system-panel">
          <div className="section-heading">
            <div>
              <h2>Studio health</h2>
              <p>A solid foundation for your next idea.</p>
            </div>
            <span className="tiny-label">LIVE</span>
          </div>
          <ErrorNotice error={health.error} />
          {[
            ["PostgreSQL 17", health.data?.checks.postgres],
            ["Redis queue", health.data?.checks.redis],
          ].map(([label, value]) => (
            <div className="health-row" key={label}>
              <span>{label}</span>
              <span className={value === "ok" ? "health-ok" : "muted"}>
                <span className="status-dot" />
                {value === "ok" ? "Connected" : "Checking"}
              </span>
            </div>
          ))}
          <div className="health-row">
            <span>Media storage</span>
            <Link to="/jobs">
              Run verification
              <ArrowUpRight size={13} />
            </Link>
          </div>
          <div className="health-note">
            <Check size={16} />
            <span>
              No paid AI providers enabled.
              <br />
              Create freely. Connect when ready.
            </span>
          </div>
          <Link to="/jobs" className="button button-outline full">
            <ArrowDownToLine size={15} />
            Open job monitor
          </Link>
        </section>
      </div>
      <section className="workflow-strip">
        <div className="workflow-heading">
          <Clapperboard size={20} />
          <div>
            <h3>One connected creative workflow</h3>
            <p>From first idea to final applause.</p>
          </div>
        </div>
        <div className="workflow-steps">
          {[
            "Artist",
            "Direction",
            "Production",
            "Quality review",
            "Release",
          ].map((s, i) => (
            <div key={s} className={i === 0 ? "current" : ""}>
              <span>{String(i + 1).padStart(2, "0")}</span>
              {s}
              {i < 4 && <ArrowRight size={12} />}
            </div>
          ))}
        </div>
        <Link to="/roadmap" aria-label="See workflow roadmap">
          <ArrowUpRight size={21} />
        </Link>
      </section>
    </>
  );
}
