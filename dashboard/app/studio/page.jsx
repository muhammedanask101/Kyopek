"use client";

import { useEffect, useState } from "react";

import { ActionButton, EmptyState, Field, InlineNotice, PageHeader, Panel, SectionLabel, StatCard, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";

const STORAGE_KEY = "vibe_architecture_studio_session";

const defaultForm = {
  title: "",
  category: "interiors",
  property_type: "apartment",
  location: "Bengaluru",
  budget_inr: "",
  timeline: "",
  style_notes: "",
  spaces: "Living room, bedroom, kitchen",
  room_count: "",
  area_sqft: "",
  description: ""
};

export default function StudioPage() {
  const [form, setForm] = useState(defaultForm);
  const [session, setSession] = useState(null);
  const [workspace, setWorkspace] = useState(null);
  const [message, setMessage] = useState("");
  const [asset, setAsset] = useState({ kind: "reference", title: "", url: "", notes: "" });
  const [signerName, setSignerName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (!parsed?.projectId || !parsed?.token) return;
      setSession(parsed);
    } catch {}
  }, []);

  useEffect(() => {
    if (!session?.projectId || !session?.token) return;
    void loadWorkspace(session);
  }, [session]);

  async function loadWorkspace(activeSession = session) {
    if (!activeSession?.projectId || !activeSession?.token) return;
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest(`/api/v2/projects/${activeSession.projectId}?token=${encodeURIComponent(activeSession.token)}`);
      setWorkspace(data);
    } catch (err) {
      setError(err.message || "Could not load project.");
    } finally {
      setLoading(false);
    }
  }

  async function createProject() {
    setLoading(true);
    setError("");
    try {
      const payload = {
        ...form,
        spaces: form.spaces
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean)
      };
      const data = await apiRequest("/api/v2/projects", { method: "POST", body: payload });
      const nextSession = { projectId: data.project.project_id, token: data.access_token };
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(nextSession));
      setSession(nextSession);
      setWorkspace(data);
    } catch (err) {
      setError(err.message || "Could not create project.");
    } finally {
      setLoading(false);
    }
  }

  async function postAction(path, body, reset) {
    if (!session?.projectId || !session?.token) return;
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest(path, { method: "POST", body });
      setWorkspace(data);
      if (reset) reset();
    } catch (err) {
      setError(err.message || "Request failed.");
    } finally {
      setLoading(false);
    }
  }

  const latestOffer = workspace?.contract_offers?.[0] || null;

  return (
    <main className="min-h-screen bg-[radial-gradient(circle_at_top_left,_rgba(183,106,58,0.16),_transparent_22%),radial-gradient(circle_at_78%_20%,_rgba(22,87,75,0.16),_transparent_18%),linear-gradient(180deg,_#f6ede2,_#edf4ef)] px-4 py-4 md:px-6 md:py-6">
      <div className="mx-auto max-w-[1500px] space-y-6">
        <PageHeader
          eyebrow="Consumer Studio"
          title="Build a project in an agentic, vibe-first workflow"
          description="Create the brief, talk to the design agent, attach references, and move the project into reviewer-approved contractor handoff when you're satisfied."
          action={
            <div className="flex flex-wrap gap-2">
              <ActionButton tone="secondary" onClick={() => loadWorkspace()} disabled={!session || loading} type="button">
                Refresh
              </ActionButton>
              <ActionButton onClick={createProject} disabled={loading} type="button">
                {session ? "Create New Project" : "Start Project"}
              </ActionButton>
            </div>
          }
        />
        {error ? <InlineNotice tone="error">{error}</InlineNotice> : null}
        {!workspace ? (
          <Panel title="Start a project" subtitle="This creates a private project workspace token in your browser so you can keep iterating without logging in.">
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              <Field label="Project title">
                <input value={form.title} onChange={(event) => setForm((state) => ({ ...state, title: event.target.value }))} placeholder="Monsoon-ready Pune villa refresh" />
              </Field>
              <Field label="Category">
                <select value={form.category} onChange={(event) => setForm((state) => ({ ...state, category: event.target.value }))}>
                  <option value="interiors">Interiors</option>
                  <option value="renovation">Renovation</option>
                  <option value="new_build">New Build</option>
                  <option value="commercial">Commercial Fit-Out</option>
                </select>
              </Field>
              <Field label="Property type">
                <input value={form.property_type} onChange={(event) => setForm((state) => ({ ...state, property_type: event.target.value }))} placeholder="Apartment, villa, office..." />
              </Field>
              <Field label="Location">
                <input value={form.location} onChange={(event) => setForm((state) => ({ ...state, location: event.target.value }))} />
              </Field>
              <Field label="Budget (INR)">
                <input value={form.budget_inr} onChange={(event) => setForm((state) => ({ ...state, budget_inr: event.target.value }))} placeholder="3500000" />
              </Field>
              <Field label="Timeline">
                <input value={form.timeline} onChange={(event) => setForm((state) => ({ ...state, timeline: event.target.value }))} placeholder="16 weeks" />
              </Field>
              <Field label="Spaces" hint="Comma-separated">
                <input value={form.spaces} onChange={(event) => setForm((state) => ({ ...state, spaces: event.target.value }))} />
              </Field>
              <Field label="Room count">
                <input value={form.room_count} onChange={(event) => setForm((state) => ({ ...state, room_count: event.target.value }))} />
              </Field>
              <Field label="Area (sq ft)">
                <input value={form.area_sqft} onChange={(event) => setForm((state) => ({ ...state, area_sqft: event.target.value }))} />
              </Field>
            </div>
            <div className="mt-4 grid gap-4 lg:grid-cols-[1fr_0.9fr]">
              <Field label="Style notes">
                <textarea value={form.style_notes} onChange={(event) => setForm((state) => ({ ...state, style_notes: event.target.value }))} placeholder="Warm modern, earthy, low-clutter, hotel-like primary suite, monsoon-friendly materials..." />
              </Field>
              <Field label="Project brief">
                <textarea value={form.description} onChange={(event) => setForm((state) => ({ ...state, description: event.target.value }))} placeholder="Tell the agent what you want to change, what matters most, and what should not happen." />
              </Field>
            </div>
          </Panel>
        ) : (
          <>
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
              <StatCard label="Project Stage" value={<StatusBadge value={workspace.project.status} />} hint={workspace.project.category_label} />
              <StatCard label="Reviewer" value={<StatusBadge value={workspace.project.reviewer_status} />} hint="Internal QA before handoff" />
              <StatCard label="Client Approval" value={<StatusBadge value={workspace.project.client_approval.status} />} hint="Required before contractor outreach" />
              <StatCard label="Handoff" value={<StatusBadge value={workspace.project.handoff_status} />} hint={workspace.project.location} />
            </div>
            <div className="grid gap-6 xl:grid-cols-[0.82fr_1.18fr]">
              <Panel
                title="Agent Workspace"
                subtitle="Use chat and references to shape the project before you generate the package."
                action={
                  <div className="flex flex-wrap gap-2">
                    <ActionButton onClick={() => postAction(`/api/v2/projects/${session.projectId}/generate`, { token: session.token, mode: "package" })} disabled={loading} type="button">
                      Generate Package
                    </ActionButton>
                    <ActionButton tone="secondary" onClick={() => postAction(`/api/v2/projects/${session.projectId}/review/submit`, { token: session.token })} disabled={loading} type="button">
                      Submit For Review
                    </ActionButton>
                  </div>
                }
              >
                <SectionLabel>Conversation</SectionLabel>
                <div className="space-y-3">
                  {(workspace.messages || []).map((row) => (
                    <div key={row.message_id} className="rounded-[22px] border border-white/70 bg-sand/55 px-4 py-4">
                      <div className="text-[11px] uppercase tracking-[0.18em] text-ink/48">{row.author}</div>
                      <div className="mt-2 text-sm leading-6 text-ink/75">{row.content}</div>
                    </div>
                  ))}
                  {!workspace.messages?.length ? <EmptyState title="No messages yet" description="Start by telling the design agent what vibe, problems, and constraints matter." /> : null}
                </div>
                <div className="mt-4 space-y-3">
                  <textarea value={message} onChange={(event) => setMessage(event.target.value)} placeholder="Example: I want a calm earthy living room, concealed storage, monsoon-safe finishes, and a more premium primary suite." />
                  <ActionButton
                    onClick={() => postAction(`/api/v2/projects/${session.projectId}/messages`, { token: session.token, content: message }, () => setMessage(""))}
                    disabled={loading || !message.trim()}
                    type="button"
                  >
                    Send Message
                  </ActionButton>
                </div>
                <SectionLabel>References</SectionLabel>
                <div className="mt-2 grid gap-3 md:grid-cols-2">
                  {(workspace.assets || []).map((row) => (
                    <div key={row.asset_id} className="rounded-[22px] border border-white/70 bg-white/72 px-4 py-4">
                      <div className="text-xs uppercase tracking-[0.18em] text-ink/45">{row.kind}</div>
                      <div className="mt-2 font-semibold">{row.title}</div>
                      {row.notes ? <div className="mt-2 text-sm leading-6 text-ink/66">{row.notes}</div> : null}
                    </div>
                  ))}
                </div>
                <div className="mt-4 grid gap-3 md:grid-cols-2">
                  <Field label="Reference type">
                    <select value={asset.kind} onChange={(event) => setAsset((state) => ({ ...state, kind: event.target.value }))}>
                      <option value="reference">Reference</option>
                      <option value="photo">Photo</option>
                      <option value="pdf">PDF</option>
                      <option value="measurement">Measurement</option>
                    </select>
                  </Field>
                  <Field label="Title">
                    <input value={asset.title} onChange={(event) => setAsset((state) => ({ ...state, title: event.target.value }))} />
                  </Field>
                  <Field label="URL">
                    <input value={asset.url} onChange={(event) => setAsset((state) => ({ ...state, url: event.target.value }))} placeholder="Optional link" />
                  </Field>
                  <Field label="Notes">
                    <input value={asset.notes} onChange={(event) => setAsset((state) => ({ ...state, notes: event.target.value }))} placeholder="What the agent should notice" />
                  </Field>
                </div>
                <div className="mt-3">
                  <ActionButton
                    tone="secondary"
                    onClick={() => postAction(`/api/v2/projects/${session.projectId}/assets`, { token: session.token, ...asset }, () => setAsset({ kind: "reference", title: "", url: "", notes: "" }))}
                    disabled={loading}
                    type="button"
                  >
                    Add Reference
                  </ActionButton>
                </div>
              </Panel>
              <div className="space-y-6">
                <Panel title="Design Brief" subtitle="The current synthesized direction from your prompts, references, and site context.">
                  {workspace.design_brief?.headline ? (
                    <div className="space-y-4">
                      <div className="text-2xl font-semibold tracking-[-0.03em]">{workspace.design_brief.headline}</div>
                      <p className="text-sm leading-7 text-ink/68">{workspace.design_brief.summary}</p>
                      <div className="rounded-[22px] border border-white/70 bg-[#fff8ef] px-4 py-4 text-sm leading-6 text-ink/72">{workspace.design_brief.project_story}</div>
                    </div>
                  ) : (
                    <EmptyState title="Nothing generated yet" description="Generate the package after you have enough context in the workspace." />
                  )}
                </Panel>
                <Panel title="Artifacts" subtitle="Concept outputs the agent is preparing for review and execution handoff.">
                  <div className="space-y-3">
                    {(workspace.design_artifacts || []).map((artifact) => (
                      <div key={artifact.artifact_id} className="rounded-[24px] border border-white/70 bg-white/72 px-4 py-4">
                        <div className="text-[11px] uppercase tracking-[0.18em] text-ink/45">{artifact.type}</div>
                        <div className="mt-2 font-semibold">{artifact.title}</div>
                        {artifact.body ? <div className="mt-2 text-sm leading-6 text-ink/68">{artifact.body}</div> : null}
                        {artifact.items?.length ? <div className="mt-2 text-sm leading-6 text-ink/68">{artifact.items.join(" | ")}</div> : null}
                      </div>
                    ))}
                  </div>
                </Panel>
                <Panel title="Construction Package" subtitle="This is the reviewer-checked package that eventually becomes the contractor handoff basis.">
                  {workspace.construction_package?.design_direction ? (
                    <div className="space-y-4">
                      <div className="rounded-[22px] border border-white/70 bg-[#f8f4ec] px-4 py-4">
                        <div className="text-lg font-semibold">{workspace.construction_package.design_direction.headline}</div>
                        <div className="mt-2 text-sm leading-6 text-ink/68">{workspace.construction_package.design_direction.summary}</div>
                        <div className="mt-3 text-sm text-ink/58">Palette: {(workspace.construction_package.design_direction.palette || []).join(", ")}</div>
                        <div className="mt-1 text-sm text-ink/58">Materials: {(workspace.construction_package.design_direction.materials || []).join(", ")}</div>
                      </div>
                      <div className="grid gap-3 md:grid-cols-2">
                        <MiniList title="Deliverables" items={workspace.construction_package.deliverables} />
                        <MiniList title="Execution Scope" items={workspace.construction_package.execution_scope} />
                        <MiniList title="Dependencies" items={workspace.construction_package.dependencies} />
                        <MiniList title="Exclusions" items={workspace.construction_package.exclusions} />
                      </div>
                      <MiniList title="Reviewer Checklist" items={workspace.construction_package.reviewer_checklist?.pending_items || []} emptyLabel="Package currently satisfies the reviewer checklist." />
                    </div>
                  ) : (
                    <EmptyState title="Construction package pending" description="Generate the package to see scope, dependencies, exclusions, and handoff clauses." />
                  )}
                </Panel>
                <Panel title="Move Forward" subtitle="After reviewer approval, you can explicitly authorize contractor outreach and sign the offer package.">
                  <div className="grid gap-4 md:grid-cols-2">
                    <Field label="Signer name">
                      <input value={signerName} onChange={(event) => setSignerName(event.target.value)} placeholder="Client signer name" />
                    </Field>
                    <div className="flex items-end gap-2">
                      <ActionButton
                        onClick={() => postAction(`/api/v2/projects/${session.projectId}/client-approval`, { token: session.token, approved: true, signer_name: signerName })}
                        disabled={loading || workspace.project.reviewer_status !== "approved"}
                        type="button"
                      >
                        Approve Handoff
                      </ActionButton>
                      <ActionButton
                        tone="secondary"
                        onClick={() => latestOffer && postAction(`/api/v2/contract-offers/${latestOffer.offer_id}/client-sign`, { project_token: session.token, signer_name: signerName || "Client" })}
                        disabled={loading || !latestOffer || latestOffer.state !== "drafted"}
                        type="button"
                      >
                        Sign Latest Offer
                      </ActionButton>
                    </div>
                  </div>
                  <div className="mt-4 grid gap-3 md:grid-cols-2">
                    {(workspace.contractor_matches || []).map((contractor) => (
                      <div key={contractor.contractor_id} className="rounded-[24px] border border-white/70 bg-white/72 px-4 py-4">
                        <div className="font-semibold">{contractor.name}</div>
                        <div className="mt-1 text-sm text-ink/58">
                          {contractor.city} | {(contractor.specialties || []).join(", ")}
                        </div>
                        <div className="mt-2 text-sm leading-6 text-ink/68">{contractor.profile_summary}</div>
                      </div>
                    ))}
                  </div>
                  {latestOffer ? (
                    <div className="mt-4 rounded-[24px] border border-white/70 bg-[#fff8ef] px-4 py-4">
                      <div className="flex items-center justify-between gap-3">
                        <div className="font-semibold">Latest Offer</div>
                        <StatusBadge value={latestOffer.state} />
                      </div>
                      <div className="mt-2 text-sm leading-6 text-ink/68">{latestOffer.summary}</div>
                    </div>
                  ) : null}
                </Panel>
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  );
}

function MiniList({ title, items, emptyLabel = "No items yet." }) {
  const rows = items || [];
  return (
    <div className="rounded-[22px] border border-white/70 bg-white/72 px-4 py-4">
      <div className="text-[11px] uppercase tracking-[0.2em] text-ink/45">{title}</div>
      <div className="mt-3 space-y-2 text-sm leading-6 text-ink/68">
        {rows.length ? rows.map((item, index) => <div key={`${title}-${index}`}>{item}</div>) : <div>{emptyLabel}</div>}
      </div>
    </div>
  );
}
