"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { ActionButton, Field, InlineNotice, LoadingBlock, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";

export default function ContractorOfferPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const offerId = String(params?.offerId || "");
  const token = String(searchParams.get("token") || "");
  const [contractorName, setContractorName] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const offerQuery = useQuery({
    queryKey: ["public-offer", offerId, token],
    queryFn: () => apiRequest(`/api/v2/contract-offers/${offerId}?token=${encodeURIComponent(token)}`),
    enabled: !!offerId && !!token
  });

  const offer = offerQuery.data?.offer;
  const project = offerQuery.data?.project;
  const contractor = offerQuery.data?.contractor;

  const canRespond = useMemo(() => {
    const state = String(offer?.state || "");
    return state === "awaiting_contractor";
  }, [offer?.state]);

  async function submitDecision(decision) {
    setError("");
    setSuccess("");
    try {
      const result = await apiRequest(`/api/v2/contract-offers/${offerId}/contractor-decision`, {
        method: "POST",
        body: {
          contractor_token: token,
          decision,
          contractor_name: contractorName || contractor?.name || "",
          notes
        }
      });
      setSuccess(decision === "accept" ? "Offer accepted successfully." : "Counter message sent successfully.");
      await offerQuery.refetch();
      return result;
    } catch (err) {
      setError(err.message || "Could not submit your decision.");
      return null;
    }
  }

  if (!token) {
    return (
      <main className="min-h-screen bg-[linear-gradient(180deg,_#f6eee3,_#eef4ef)] px-4 py-8">
        <div className="mx-auto max-w-4xl">
          <InlineNotice tone="error">A contractor access token is required for this page.</InlineNotice>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[radial-gradient(circle_at_top_left,_rgba(183,106,58,0.16),_transparent_22%),radial-gradient(circle_at_78%_20%,_rgba(26,86,77,0.16),_transparent_18%),linear-gradient(180deg,_#f7efe4,_#edf3ee)] px-4 py-6 md:px-6 md:py-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <PageHeader
          eyebrow="Contractor Offer"
          title={project?.title || "Execution Offer"}
          description="Review the package, confirm clarity on scope and exclusions, then accept or counter from the same secure link."
          action={<Link className="rounded-[18px] border border-white/70 bg-white/75 px-4 py-3 text-sm font-semibold text-ink" href="/">Vibe Architecture</Link>}
        />
        {offerQuery.isLoading ? <LoadingBlock label="Loading offer..." /> : null}
        {offerQuery.error ? <InlineNotice tone="error">{offerQuery.error.message}</InlineNotice> : null}
        {error ? <InlineNotice tone="error">{error}</InlineNotice> : null}
        {success ? <InlineNotice tone="success">{success}</InlineNotice> : null}
        {offer ? (
          <div className="grid gap-6 xl:grid-cols-[0.86fr_1.14fr]">
            <Panel title="Offer Snapshot" subtitle={`${project?.category_label || "Project"} | ${project?.location || ""}`}>
              <div className="rounded-[24px] border border-white/80 bg-[#fff8ef] px-4 py-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="font-semibold">Offer state</div>
                  <StatusBadge value={offer.state} />
                </div>
                <div className="mt-3 text-sm leading-6 text-ink/68">{offer.summary}</div>
              </div>
              <div className="mt-4 grid gap-3 md:grid-cols-2">
                <MiniSection title="Contractor" items={[contractor?.name || "", contractor?.city || "", (contractor?.specialties || []).join(", ")]} />
                <MiniSection title="Commercial intent" items={[offer.terms?.target_budget_inr || "Budget not stated", offer.terms?.target_timeline || "Timeline not stated"]} />
              </div>
              <div className="mt-4">
                <Field label="Contractor name">
                  <input value={contractorName} onChange={(event) => setContractorName(event.target.value)} placeholder={contractor?.name || "Your name"} />
                </Field>
                <Field label="Response note" hint="Use this to clarify sequencing, assumptions, or the basis of a counter.">
                  <textarea value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="Example: We can execute this after site validation, but timeline depends on client material approvals." />
                </Field>
                <div className="mt-3 flex flex-wrap gap-2">
                  <ActionButton onClick={() => submitDecision("accept")} disabled={!canRespond} type="button">
                    Accept Offer
                  </ActionButton>
                  <ActionButton tone="secondary" onClick={() => submitDecision("counter")} disabled={!canRespond} type="button">
                    Send Counter
                  </ActionButton>
                </div>
                {!canRespond ? <div className="mt-3 text-sm text-ink/58">This offer is no longer awaiting contractor action.</div> : null}
              </div>
            </Panel>
            <div className="space-y-6">
              <Panel title="Scope and Deliverables" subtitle="The reviewed package basis for the execution offer.">
                <div className="grid gap-3 md:grid-cols-2">
                  <MiniSection title="Scope Summary" items={offer.terms?.scope_summary || []} />
                  <MiniSection title="Deliverables" items={offer.terms?.deliverables || []} />
                  <MiniSection title="Assumptions" items={offer.terms?.assumptions || []} />
                  <MiniSection title="Dependencies" items={offer.terms?.dependencies || []} />
                </div>
              </Panel>
              <Panel title="Client Protection Clauses" subtitle="These clauses exist to keep scope and dispute boundaries explicit before execution starts.">
                <MiniSection title="Clauses" items={offer.terms?.client_protection_clauses || []} />
                <div className="mt-4 rounded-[24px] border border-white/80 bg-white/75 px-4 py-4 text-sm leading-6 text-ink/68">
                  Exclusions: {(offer.terms?.exclusions || []).join(", ") || "None stated"}
                </div>
              </Panel>
            </div>
          </div>
        ) : null}
      </div>
    </main>
  );
}

function MiniSection({ title, items }) {
  const rows = (items || []).filter(Boolean);
  return (
    <div className="rounded-[22px] border border-white/70 bg-white/72 px-4 py-4">
      <div className="text-[11px] uppercase tracking-[0.2em] text-ink/45">{title}</div>
      <div className="mt-3 space-y-2 text-sm leading-6 text-ink/68">
        {rows.length ? rows.map((item, index) => <div key={`${title}-${index}`}>{item}</div>) : <div>No items provided.</div>}
      </div>
    </div>
  );
}
