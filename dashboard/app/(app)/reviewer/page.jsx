"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { ActionButton, EmptyState, Field, InlineNotice, LoadingBlock, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function ReviewerPage() {
  const token = useAuthStore((state) => state.accessToken);
  const user = useAuthStore((state) => state.user);
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [reviewNotes, setReviewNotes] = useState("");
  const [offerNotes, setOfferNotes] = useState("");
  const [issuedOfferLink, setIssuedOfferLink] = useState("");
  const [error, setError] = useState("");

  const queueQuery = useQuery({
    queryKey: ["v2-reviewer-projects", token],
    queryFn: () => apiRequest("/api/v2/reviewer/projects", { token }),
    enabled: !!token
  });

  useEffect(() => {
    if (!selectedProjectId && queueQuery.data?.length) {
      setSelectedProjectId(queueQuery.data[0].project_id);
    }
  }, [queueQuery.data, selectedProjectId]);

  const detailQuery = useQuery({
    queryKey: ["v2-reviewer-project", token, selectedProjectId],
    queryFn: () => apiRequest(`/api/v2/reviewer/projects/${selectedProjectId}`, { token }),
    enabled: !!token && !!selectedProjectId
  });

  async function runAction(path, body) {
    setError("");
    try {
      const data = await apiRequest(path, { token, method: "POST", body });
      await queueQuery.refetch();
      await detailQuery.refetch();
      return data;
    } catch (err) {
      setError(err.message || "Request failed.");
      return null;
    }
  }

  const detail = detailQuery.data;
  const latestOffer = detail?.contract_offers?.[0] || null;

  return (
    <>
      <PageHeader
        eyebrow="Internal Console"
        title="Reviewer Queue"
        description="Approve construction packages, request revisions, issue contractor offers, and keep the client-to-contractor execution contract clear."
        action={<div className="rounded-[18px] border border-white/70 bg-white/75 px-4 py-3 text-sm text-ink/62">{user?.email || "Internal reviewer"}</div>}
      />
      {error ? <InlineNotice tone="error">{error}</InlineNotice> : null}
      {queueQuery.isLoading ? <LoadingBlock label="Loading review queue..." /> : null}
      {queueQuery.error ? <InlineNotice tone="error">{queueQuery.error.message}</InlineNotice> : null}
      <div className="grid gap-6 xl:grid-cols-[0.78fr_1.22fr]">
        <Panel title="Queue" subtitle="Projects waiting on internal QA or handoff follow-through.">
          <div className="space-y-3">
            {(queueQuery.data || []).map((row) => {
              const active = row.project_id === selectedProjectId;
              return (
                <button
                  key={row.project_id}
                  className={`w-full rounded-[24px] border px-4 py-4 text-left transition ${active ? "border-transparent bg-ink text-white" : "border-white/70 bg-white/72 text-ink"}`}
                  onClick={() => setSelectedProjectId(row.project_id)}
                  type="button"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="font-semibold">{row.title}</div>
                    <StatusBadge value={row.reviewer_status} />
                  </div>
                  <div className={`mt-2 text-sm ${active ? "text-white/72" : "text-ink/58"}`}>
                    {row.category} | {row.location}
                  </div>
                  <div className={`mt-2 text-sm ${active ? "text-white/72" : "text-ink/58"}`}>
                    Handoff: {row.handoff_status} | Client: {row.client_approval_status}
                  </div>
                  {row.pending_items?.length ? (
                    <div className={`mt-2 text-xs ${active ? "text-white/70" : "text-ink/50"}`}>Pending: {row.pending_items[0]}</div>
                  ) : null}
                </button>
              );
            })}
            {!queueQuery.data?.length ? <EmptyState title="No active projects" description="Once customers start using the studio, projects will appear here for review and contractor handoff." /> : null}
          </div>
        </Panel>
        <div className="space-y-6">
          {detailQuery.isLoading ? <LoadingBlock label="Loading project detail..." /> : null}
          {detailQuery.error ? <InlineNotice tone="error">{detailQuery.error.message}</InlineNotice> : null}
          {detail ? (
            <>
              <Panel
                title={detail.project.title}
                subtitle={`${detail.project.category_label} | ${detail.project.location}`}
                action={
                  <div className="flex flex-wrap gap-2">
                    <ActionButton onClick={() => runAction(`/api/v2/reviewer/projects/${detail.project.project_id}/decision`, { decision: "approve", notes: reviewNotes })} type="button">
                      Approve Package
                    </ActionButton>
                    <ActionButton tone="secondary" onClick={() => runAction(`/api/v2/reviewer/projects/${detail.project.project_id}/decision`, { decision: "changes_requested", notes: reviewNotes })} type="button">
                      Request Changes
                    </ActionButton>
                  </div>
                }
              >
                <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                  <Metric title="Status" value={<StatusBadge value={detail.project.status} />} />
                  <Metric title="Reviewer" value={<StatusBadge value={detail.project.reviewer_status} />} />
                  <Metric title="Client" value={<StatusBadge value={detail.project.client_approval.status} />} />
                  <Metric title="Handoff" value={<StatusBadge value={detail.project.handoff_status} />} />
                </div>
                <div className="mt-4 grid gap-4 lg:grid-cols-[1fr_0.92fr]">
                  <div className="rounded-[24px] border border-white/70 bg-sand/55 px-4 py-4">
                    <div className="text-[11px] uppercase tracking-[0.2em] text-ink/45">Design brief</div>
                    <div className="mt-3 text-xl font-semibold">{detail.design_brief.headline || "Awaiting generated brief"}</div>
                    <div className="mt-3 text-sm leading-6 text-ink/66">{detail.design_brief.summary || detail.project.description}</div>
                    <div className="mt-3 text-sm text-ink/58">Spaces: {(detail.project.site_context?.spaces || []).join(", ") || "Not listed yet"}</div>
                    <div className="mt-1 text-sm text-ink/58">Budget: {detail.project.budget?.target_inr || "Not set"} | Timeline: {detail.project.budget?.timeline || "Not set"}</div>
                  </div>
                  <Field label="Reviewer notes">
                    <textarea value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} placeholder="What must change or what has been validated?" />
                  </Field>
                </div>
              </Panel>
              <Panel title="Execution Package" subtitle="The package that will drive contractor outreach after client approval.">
                <div className="grid gap-3 md:grid-cols-2">
                  <MiniList title="Deliverables" items={detail.construction_package.deliverables} />
                  <MiniList title="Execution Scope" items={detail.construction_package.execution_scope} />
                  <MiniList title="Dependencies" items={detail.construction_package.dependencies} />
                  <MiniList title="Exclusions" items={detail.construction_package.exclusions} />
                </div>
                <div className="mt-4 rounded-[24px] border border-white/70 bg-white/75 px-4 py-4">
                  <div className="text-[11px] uppercase tracking-[0.2em] text-ink/45">Checklist</div>
                  <div className="mt-3 text-sm leading-6 text-ink/68">
                    {detail.construction_package.reviewer_checklist?.pending_items?.length
                      ? detail.construction_package.reviewer_checklist.pending_items.join(" | ")
                      : "Checklist currently passes the deterministic review gate."}
                  </div>
                </div>
              </Panel>
              <Panel title="Contractor Handoff" subtitle="Issue an offer after reviewer approval and explicit client approval.">
                <div className="grid gap-3 md:grid-cols-2">
                  {(detail.contractor_matches || []).map((contractor) => (
                    <div key={contractor.contractor_id} className="rounded-[24px] border border-white/70 bg-white/72 px-4 py-4">
                      <div className="flex items-center justify-between gap-3">
                        <div className="font-semibold">{contractor.name}</div>
                        <ActionButton
                          onClick={async () => {
                            const result = await runAction(`/api/v2/reviewer/projects/${detail.project.project_id}/contract-offers`, { contractor_id: contractor.contractor_id });
                            if (result?.offer_id && result?.contractor_token && typeof window !== "undefined") {
                              setIssuedOfferLink(`${window.location.origin}/offer/${result.offer_id}?token=${encodeURIComponent(result.contractor_token)}`);
                            }
                          }}
                          disabled={detail.project.client_approval.status !== "approved" || detail.project.reviewer_status !== "approved"}
                          type="button"
                        >
                          Issue Offer
                        </ActionButton>
                      </div>
                      <div className="mt-2 text-sm text-ink/58">
                        {contractor.city} | {(contractor.specialties || []).join(", ")}
                      </div>
                      <div className="mt-2 text-sm leading-6 text-ink/68">{contractor.profile_summary}</div>
                    </div>
                  ))}
                </div>
                {latestOffer ? (
                  <div className="mt-4 rounded-[24px] border border-white/70 bg-[#fff7eb] px-4 py-4">
                    <div className="flex items-center justify-between gap-3">
                      <div className="font-semibold">Latest Offer</div>
                      <StatusBadge value={latestOffer.state} />
                    </div>
                    <div className="mt-2 text-sm leading-6 text-ink/68">{latestOffer.summary}</div>
                    {issuedOfferLink ? (
                      <Field label="Contractor review link" hint="Share this exact link with the selected contractor.">
                        <input readOnly value={issuedOfferLink} />
                      </Field>
                    ) : null}
                    <Field label="Offer note" hint="Use this when recording an internal contractor accept/counter outcome from the reviewer console.">
                      <input value={offerNotes} onChange={(event) => setOfferNotes(event.target.value)} />
                    </Field>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <ActionButton onClick={() => runAction(`/api/v2/reviewer/contract-offers/${latestOffer.offer_id}/decision`, { decision: "accept", notes: offerNotes })} type="button">
                        Simulate Accept
                      </ActionButton>
                      <ActionButton tone="secondary" onClick={() => runAction(`/api/v2/reviewer/contract-offers/${latestOffer.offer_id}/decision`, { decision: "counter", notes: offerNotes })} type="button">
                        Simulate Counter
                      </ActionButton>
                    </div>
                  </div>
                ) : null}
              </Panel>
            </>
          ) : (
            <EmptyState title="Select a project" description="Choose a queue item to review the generated package and handoff state." />
          )}
        </div>
      </div>
    </>
  );
}

function Metric({ title, value }) {
  return (
    <div className="rounded-[22px] border border-white/70 bg-sand/55 px-4 py-4">
      <div className="text-[11px] uppercase tracking-[0.18em] text-ink/45">{title}</div>
      <div className="mt-3">{value}</div>
    </div>
  );
}

function MiniList({ title, items }) {
  return (
    <div className="rounded-[22px] border border-white/70 bg-white/72 px-4 py-4">
      <div className="text-[11px] uppercase tracking-[0.2em] text-ink/45">{title}</div>
      <div className="mt-3 space-y-2 text-sm leading-6 text-ink/68">
        {(items || []).length ? (items || []).map((item, index) => <div key={`${title}-${index}`}>{item}</div>) : <div>No items yet.</div>}
      </div>
    </div>
  );
}
