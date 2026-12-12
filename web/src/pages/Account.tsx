import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio, type Me, type Workspace } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
import { WorkspaceBudget } from "../components/WorkspaceBudget";
type Member = { id: string; name: string; email: string; role: string };
type Login = {
  id: string;
  expires_at: string;
  current: boolean;
  revoked: boolean;
  service: boolean;
};
export default function Account() {
  const { workspace } = useStudio();
  const client = useQueryClient();
  const [message, setMessage] = useState("");
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me") });
  const spaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: () => api<Workspace[]>("/workspaces"),
  });
  const role = spaces.data?.find((w) => w.id === workspace)?.role;
  const admin = role === "owner" || role === "administrator";
  const members = useQuery({
    queryKey: ["members", workspace],
    queryFn: () => api<Member[]>(`/workspaces/${workspace}/members`),
  });
  const sessions = useQuery({
    queryKey: ["sessions"],
    queryFn: () => api<Login[]>("/auth/sessions"),
  });
  const invitations = useQuery({
    queryKey: ["invitations", workspace],
    queryFn: () =>
      api<{ id: string; email: string; role: string; accepted: boolean }[]>(
        `/workspaces/${workspace}/invitations`,
      ),
    enabled: admin,
  });
  const edit = useMutation({
    mutationFn: ({
      path,
      data,
      method = "POST",
    }: {
      path: string;
      data?: unknown;
      method?: string;
    }) =>
      api<Record<string, string>>(path, {
        method,
        body: data ? JSON.stringify(data) : undefined,
      }),
    onSuccess: (r) => {
      setMessage(
        r.token
          ? `Invitation token (copy now; no email was sent): ${r.token}`
          : "Saved",
      );
      client.invalidateQueries();
    },
  });
  return (
    <>
      <PageHeading
        eyebrow="USER MANAGEMENT"
        title="Your people. Your workspace."
        description="Manage your account, collaborators, and revocable sessions."
      />
      <ErrorNotice error={me.error || members.error || edit.error} />
      {message && (
        <div role="status" className="success mono">
          {message}
        </div>
      )}
      <div className="dashboard-columns">
        <section className="panel account-panel">
          <h2>{me.data?.display_name}</h2>
          <p>{me.data?.email || "Local development account"}</p>
          <small>
            Identity provider: {me.data?.provider}. YouTube access is not
            connected.
          </small>
          <h3>Authorize your CLI</h3>
          <p>
            Only approve a code shown by a musicstudio auth login command you
            started.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              edit.mutate({
                path: "/auth/cli/approve",
                data: { user_code: f.get("code") },
              });
              e.currentTarget.reset();
            }}
          >
            <label>
              CLI authorization code
              <input name="code" required minLength={8} maxLength={12} />
            </label>
            <Button disabled={edit.isPending}>Authorize this CLI</Button>
          </form>
          <h3>Create a team workspace</h3>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              edit.mutate({
                path: "/workspaces",
                data: { name: f.get("name") },
              });
              e.currentTarget.reset();
            }}
          >
            <label>
              Workspace name
              <input name="name" required maxLength={160} />
            </label>
            <Button disabled={edit.isPending}>Create workspace</Button>
          </form>
          <h3>Accept an invitation</h3>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              edit.mutate({
                path: "/invitations/accept",
                data: { token: f.get("token") },
              });
            }}
          >
            <label>
              Invitation token
              <input name="token" required minLength={20} maxLength={200} />
            </label>
            <small>
              Requires the verified Google email addressed in the invitation.
            </small>
            <Button disabled={edit.isPending}>Accept invitation</Button>
          </form>
        </section>
        <section className="panel account-panel">
          <h2>Workspace members</h2>
          {members.data?.map((m) => (
            <div className="member-row" key={m.id}>
              <div>
                <strong>{m.name}</strong>
                <small>{m.email || "Local identity"}</small>
              </div>
              {admin && m.role !== "owner" ? (
                <>
                  <select
                    aria-label={`Role for ${m.name}`}
                    value={m.role}
                    onChange={(e) =>
                      edit.mutate({
                        path: `/workspaces/${workspace}/members/${m.id}`,
                        method: "PATCH",
                        data: { role: e.target.value },
                      })
                    }
                  >
                    {["administrator", "producer", "reviewer", "viewer"].map(
                      (r) => (
                        <option key={r}>{r}</option>
                      ),
                    )}
                  </select>
                  <Button
                    variant="outline"
                    onClick={() =>
                      edit.mutate({
                        path: `/workspaces/${workspace}/members/${m.id}`,
                        method: "DELETE",
                      })
                    }
                  >
                    Remove
                  </Button>
                </>
              ) : (
                <span className="badge">{m.role}</span>
              )}
            </div>
          ))}
          {admin && (
            <>
              <h3>Invite a collaborator</h3>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  edit.mutate({
                    path: `/workspaces/${workspace}/invitations`,
                    data: { email: f.get("email"), role: f.get("role") },
                  });
                }}
              >
                <label>
                  Verified Google email
                  <input name="email" type="email" required maxLength={255} />
                </label>
                <label>
                  Role
                  <select name="role" defaultValue="viewer">
                    {["viewer", "reviewer", "producer", "administrator"].map(
                      (r) => (
                        <option key={r}>{r}</option>
                      ),
                    )}
                  </select>
                </label>
                <Button disabled={edit.isPending}>Create invitation</Button>
              </form>
              <h3>Invitations</h3>
              {invitations.data?.map((i) => (
                <div className="health-row" key={i.id}>
                  <span>
                    {i.email} · {i.role}
                  </span>
                  <span>{i.accepted ? "Accepted" : "Pending"}</span>
                </div>
              ))}
            </>
          )}
        </section>
      </div>
      <WorkspaceBudget />
      <section className="panel account-panel">
        <h2>Active and recent sessions</h2>
        {sessions.data?.map((s) => (
          <div className="health-row" key={s.id}>
            <span>
              {s.current
                ? "This session"
                : s.service
                  ? "CLI / service session"
                  : "Browser session"}{" "}
              · expires {new Date(s.expires_at).toLocaleString()}
            </span>
            {s.revoked ? (
              <span className="badge">Revoked</span>
            ) : (
              <Button
                variant="outline"
                onClick={() =>
                  edit.mutate({
                    path: `/auth/sessions/${s.id}`,
                    method: "DELETE",
                  })
                }
              >
                Revoke
              </Button>
            )}
          </div>
        ))}
      </section>
    </>
  );
}
