"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ActionButton, Field, InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function ApprovalsPage() {
  const { accessToken, user } = useAuthStore();
  const queryClient = useQueryClient();
  const [selectedReviewId, setSelectedReviewId] = useState("");
  const [decisionForm, setDecisionForm] = useState({ decision: "approve", message: "", price: "", timeline: "", scope_of_work: "", conditions: "" });

  const query = useQuery({
    queryKey: ["provider-reviews", user?.business_id],
    queryFn: () => apiRequest("/api/business/provider-reviews", { token: accessToken }),
    enabled: !!accessToken && !!user?.business_id
  });

  useEffect(() => {
    if (!query.data?.length) return;
    if (!selectedReviewId || !query.data.some((row) => reviewKey(row) === selectedReviewId)) {
      setSelectedReviewId(reviewKey(query.data[0]));
    }
  }, [query.data, selectedReviewId]);

  const selected = useMemo(() => (query.data || []).find((row) => reviewKey(row) === selectedReviewId) || null, [query.data, selectedReviewId]);

  const mutation = useMutation({
    mutationFn: (payload) =>
      apiRequest(
        selected?.review_type === "change_order"
          ? `/api/business/change-orders/${selected.change_order_id}/decision`
          : `/api/business/agreements/${selected.agreement_id}/provider-decision`,
        {
        token: accessToken,
        method: "POST",
        body: payload
      }),
    onSuccess: () => {
      setDecisionForm({ decision: "approve", message: "", price: "", timeline: "", scope_of_work: "", conditions: "" });
      queryClient.invalidateQueries({ queryKey: ["provider-reviews", user?.business_id] });
      queryClient.invalidateQueries({ queryKey: ["agreements", false, user?.business_id] });
    }
  });

  const rows = query.data || [];
  const summary = useMemo(
    () => ({
      total: rows.length,
      pending: rows.filter((row) => row.review_type !== "change_order" && row.state === "pending_contractor").length,
      negotiation: rows.filter((row) => row.state === "negotiation").length,
      risky: rows.filter((row) => (row.pending_items || []).length > 0).length
    }),
    [rows]
  );

  function submitDecision(event) {
    event.preventDefault();
    const terms =
      decisionForm.decision === "counter"
        ? {
            ...(decisionForm.scope_of_work.trim() ? { scope_of_work: decisionForm.scope_of_work.trim() } : {}),
            ...(decisionForm.price ? { price: Number(decisionForm.price) } : {}),
            ...(decisionForm.timeline.trim() ? { timeline: decisionForm.timeline.trim() } : {}),
            ...(decisionForm.conditions.trim() ? { conditions: decisionForm.conditions.split("\n").map((item) => item.trim()).filter(Boolean) } : {})
          }
        : undefined;
    mutation.mutate({
      decision: decisionForm.decision,
      message: decisionForm.message,
      terms
    });
  }

  return (
    <>
      <PageHeader
        eyebrow="Approvals"
        title="Provider review queue"
        description="Approve, counter, or reject client-facing terms from the workspace instead of using WhatsApp."
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <MiniStat label="Queue" value={summary.total} />
        <MiniStat label="Pending review" value={summary.pending} />
        <MiniStat label="Negotiation returns" value={summary.negotiation} />
        <MiniStat label="Needs clarity" value={summary.risky} />
      </div>
      <div className="grid gap-6 xl:grid-cols-[0.88fr_1.12fr]">
        <Panel title="Review queue" subtitle="Items awaiting a provider-side decision from the workspace.">
          {query.isLoading ? <LoadingBlock label="Loading approval queue..." /> : null}
          {query.error ? <InlineNotice tone="error">{query.error.message}</InlineNotice> : null}
          <div className="space-y-3">
            {rows.map((row) => (
              <button
                key={reviewKey(row)}
                type="button"
                onClick={() => setSelectedReviewId(reviewKey(row))}
                className={`w-full rounded-[24px] border px-4 py-4 text-left transition ${reviewKey(row) === selectedReviewId ? "border-ink bg-ink text-white" : "border-white/80 bg-sand/45 hover:bg-white"}`}
              >
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <div className="text-sm font-semibold">{row.review_type === "change_order" ? row.change_order_id : row.agreement_id}</div>
                    <div className={`mt-1 text-xs ${reviewKey(row) === selectedReviewId ? "text-white/60" : "text-ink/46"}`}>{row.client_phone}</div>
                  </div>
                  <StatusBadge value={row.state} />
                </div>
                <div className={`mt-2 text-[11px] uppercase tracking-[0.18em] ${reviewKey(row) === selectedReviewId ? "text-white/54" : "text-ink/42"}`}>
                  {row.review_type === "change_order" ? "Signed-deal change order" : "Agreement review"}
                </div>
                <div className={`mt-3 text-sm leading-6 ${reviewKey(row) === selectedReviewId ? "text-white/75" : "text-ink/65"}`}>{row.contract_summary || "No summary available yet."}</div>
              </button>
            ))}
            {!rows.length && !query.isLoading ? <InlineNotice>No provider reviews are waiting right now.</InlineNotice> : null}
          </div>
        </Panel>

        <Panel title="Decision workspace" subtitle="Review the terms, then approve directly or send a counteroffer back through the live workflow.">
          {!selected ? <InlineNotice>Select an agreement to review.</InlineNotice> : null}
          {mutation.error ? <InlineNotice tone="error">{mutation.error.message}</InlineNotice> : null}
          {selected ? (
            <form className="space-y-5" onSubmit={submitDecision}>
              <div className="rounded-[24px] border border-ink/8 bg-sand/45 px-4 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-lg font-semibold">{selected.review_type === "change_order" ? selected.change_order_id : selected.agreement_id}</div>
                    <div className="mt-1 text-sm text-ink/56">Client: {selected.client_phone}</div>
                  </div>
                  <StatusBadge value={selected.state} />
                </div>
                <div className="mt-4 grid gap-3 md:grid-cols-3">
                  <MiniStat label="Price" value={selected.terms?.price ? `Rs ${Number(selected.terms.price).toFixed(0)}` : "-"} />
                  <MiniStat label="Timeline" value={selected.terms?.timeline || "-"} />
                  <MiniStat label="Rounds" value={selected.negotiation_rounds || 0} />
                </div>
                <div className="mt-4 rounded-[20px] bg-white px-4 py-4 text-sm leading-6 text-ink/72">
                  <strong className="text-ink">Scope:</strong> {selected.terms?.scope_of_work || "Not set"}
                </div>
                {(selected.client_intelligence?.service_provider_cautions || []).length ? (
                  <div className="mt-4 space-y-2">
                    {(selected.client_intelligence.service_provider_cautions || []).map((item) => (
                      <div key={item} className="rounded-[18px] border border-[#ecd6ab] bg-[#fff7e4] px-4 py-3 text-sm leading-6 text-[#8f6111]">
                        {item}
                      </div>
                    ))}
                  </div>
                ) : null}
                {(selected.pending_items || []).length ? (
                  <div className="mt-4 space-y-2">
                    {selected.pending_items.map((item) => (
                      <div key={item} className="rounded-[18px] border border-[#ecd6ab] bg-[#fff7e4] px-4 py-3 text-sm leading-6 text-[#8f6111]">
                        {item}
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>

              <Field label="Decision">
                <select value={decisionForm.decision} onChange={(event) => setDecisionForm((state) => ({ ...state, decision: event.target.value }))}>
                  <option value="approve">Approve</option>
                  {selected.review_type !== "change_order" ? <option value="counter">Send counteroffer</option> : null}
                  <option value="reject">Reject</option>
                </select>
              </Field>

              <Field label="Provider note">
                <textarea rows={4} value={decisionForm.message} onChange={(event) => setDecisionForm((state) => ({ ...state, message: event.target.value }))} placeholder="Add the reasoning or note the client should see." />
              </Field>

              {decisionForm.decision === "counter" ? (
                <div className="grid gap-4 md:grid-cols-2">
                  <Field label="Counter price">
                    <input type="number" value={decisionForm.price} onChange={(event) => setDecisionForm((state) => ({ ...state, price: event.target.value }))} placeholder="15000" />
                  </Field>
                  <Field label="Counter timeline">
                    <input value={decisionForm.timeline} onChange={(event) => setDecisionForm((state) => ({ ...state, timeline: event.target.value }))} placeholder="4 days" />
                  </Field>
                  <div className="md:col-span-2">
                    <Field label="Updated scope">
                      <textarea rows={3} value={decisionForm.scope_of_work} onChange={(event) => setDecisionForm((state) => ({ ...state, scope_of_work: event.target.value }))} placeholder="Describe the revised scope." />
                    </Field>
                  </div>
                  <div className="md:col-span-2">
                    <Field label="Conditions">
                      <textarea rows={3} value={decisionForm.conditions} onChange={(event) => setDecisionForm((state) => ({ ...state, conditions: event.target.value }))} placeholder="One condition per line" />
                    </Field>
                  </div>
                </div>
              ) : null}

              <ActionButton disabled={mutation.isPending} type="submit">
                {mutation.isPending ? "Submitting decision..." : "Apply provider decision"}
              </ActionButton>
            </form>
          ) : null}
        </Panel>
      </div>
    </>
  );
}

function reviewKey(row) {
  return row?.review_type === "change_order" ? row?.change_order_id : row?.agreement_id;
}
