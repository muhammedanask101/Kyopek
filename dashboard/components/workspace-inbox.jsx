"use client";

import clsx from "clsx";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import ProviderBriefPanel from "@/components/provider-brief-panel";
import { ActionButton, Field, InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function WorkspaceInbox({ mode = "inbox" }) {
  const { accessToken, user } = useAuthStore();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [selectedPhone, setSelectedPhone] = useState("");
  const [draft, setDraft] = useState("");

  const summaryQuery = useQuery({
    queryKey: ["workspace-summary", user?.business_id],
    queryFn: () => apiRequest("/api/business/workspace/summary", { token: accessToken }),
    enabled: !!accessToken && !!user?.business_id
  });

  const clientsQuery = useQuery({
    queryKey: ["workspace-clients", user?.business_id, search],
    queryFn: () => apiRequest(`/api/business/clients?search=${encodeURIComponent(search)}`, { token: accessToken }),
    enabled: !!accessToken && !!user?.business_id
  });

  useEffect(() => {
    if (!clientsQuery.data?.length) return;
    if (!selectedPhone || !clientsQuery.data.some((row) => row.phone === selectedPhone)) {
      setSelectedPhone(clientsQuery.data[0].phone);
    }
  }, [clientsQuery.data, selectedPhone]);

  const conversationQuery = useQuery({
    queryKey: ["workspace-conversation", user?.business_id, selectedPhone],
    queryFn: () => apiRequest(`/api/business/clients/${encodeURIComponent(selectedPhone)}`, { token: accessToken }),
    enabled: !!accessToken && !!user?.business_id && !!selectedPhone
  });

  const overrideMutation = useMutation({
    mutationFn: ({ active, note }) =>
      apiRequest(`/api/business/clients/${encodeURIComponent(selectedPhone)}/override`, {
        token: accessToken,
        method: "POST",
        body: { active, note }
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["workspace-clients", user?.business_id] });
      queryClient.invalidateQueries({ queryKey: ["workspace-conversation", user?.business_id, selectedPhone] });
    }
  });

  const sendMutation = useMutation({
    mutationFn: () =>
      apiRequest(`/api/business/clients/${encodeURIComponent(selectedPhone)}/messages`, {
        token: accessToken,
        method: "POST",
        body: { body: draft, keep_override: true }
      }),
    onSuccess: () => {
      setDraft("");
      queryClient.invalidateQueries({ queryKey: ["workspace-clients", user?.business_id] });
      queryClient.invalidateQueries({ queryKey: ["workspace-conversation", user?.business_id, selectedPhone] });
    }
  });

  const rows = clientsQuery.data || [];
  const conversation = conversationQuery.data || {};
  const client = conversation.client || {};
  const manualOverride = client.manual_override || conversation.state?.manual_override || {};
  const messages = conversation.messages || [];
  const agreements = conversation.agreements || [];
  const clientIntelligence = conversation.client_intelligence || {};
  const mediaAssets = conversation.media_assets || [];
  const changeOrders = conversation.change_orders || [];
  const providerBrief = conversation.provider_brief || null;
  const summary = summaryQuery.data || {};

  const filteredHeading =
    mode === "clients"
      ? "Client portfolio and active conversations"
      : "Operator inbox and manual WhatsApp override";

  return (
    <>
      <PageHeader
        eyebrow={mode === "clients" ? "Clients" : "Workspace inbox"}
        title={filteredHeading}
        description={
          mode === "clients"
            ? "Review every client, inspect the live runtime state, and jump into manual takeover when the AI should step aside."
            : "Monitor inbound conversations, take over selectively, and send messages from the business WhatsApp handle without leaving the workspace."
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <MiniStat label="Clients" value={summary.clients_total || 0} />
        <MiniStat label="Manual override" value={summary.manual_override_total || 0} />
        <MiniStat label="Pending approvals" value={summary.pending_provider_reviews || 0} />
        <MiniStat label="Pending change orders" value={summary.pending_change_orders || 0} />
      </div>
      <div className="grid gap-6 xl:grid-cols-[0.84fr_1.35fr_0.9fr]">
        <Panel title="Client list" subtitle="Search by phone, latest message, stage, or agreement reference.">
          <Field label="Search">
            <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search clients or messages" />
          </Field>
          {clientsQuery.isLoading ? <LoadingBlock label="Loading clients..." /> : null}
          {clientsQuery.error ? <InlineNotice tone="error">{clientsQuery.error.message}</InlineNotice> : null}
          <div className="mt-4 space-y-3">
            {rows.map((row) => {
              const active = row.phone === selectedPhone;
              return (
                <button
                  key={row.phone}
                  type="button"
                  onClick={() => setSelectedPhone(row.phone)}
                  className={clsx(
                    "w-full rounded-[24px] border px-4 py-4 text-left transition",
                    active ? "border-ink bg-ink text-white shadow-[0_20px_50px_-28px_rgba(20,31,45,0.8)]" : "border-white/80 bg-sand/45 hover:bg-white"
                  )}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="text-sm font-semibold">{row.phone}</div>
                    <StatusBadge value={row.agreement?.state || row.workflow_stage || "clear"} />
                  </div>
                  <div className={clsx("mt-2 text-sm leading-6", active ? "text-white/74" : "text-ink/62")}>{truncate(row.last_message || "No messages yet.")}</div>
                  <div className={clsx("mt-3 flex items-center justify-between text-xs", active ? "text-white/55" : "text-ink/46")}>
                    <span>{row.current_focus || row.workflow_stage || "idle"}</span>
                    <span>{row.last_message_at ? formatTime(row.last_message_at) : "No activity"}</span>
                  </div>
                  {row.manual_override?.active ? <div className="mt-3 text-xs font-semibold uppercase tracking-[0.18em] text-[#f7cf8d]">Manual override active</div> : null}
                </button>
              );
            })}
            {!rows.length && !clientsQuery.isLoading ? <InlineNotice>No clients matched the current search.</InlineNotice> : null}
          </div>
        </Panel>

        <Panel title="Conversation" subtitle="Live thread from the business WhatsApp handle.">
          {!selectedPhone && !clientsQuery.isLoading ? <InlineNotice>Select a client to inspect the conversation.</InlineNotice> : null}
          {conversationQuery.isLoading ? <LoadingBlock label="Loading conversation..." /> : null}
          {conversationQuery.error ? <InlineNotice tone="error">{conversationQuery.error.message}</InlineNotice> : null}
          {selectedPhone ? (
            <>
              <div className="mb-4 flex flex-wrap items-center gap-3 rounded-[24px] border border-ink/8 bg-sand/45 px-4 py-4">
                <div className="text-sm font-semibold text-ink">{selectedPhone}</div>
                <StatusBadge value={client.agreement?.state || client.workflow_stage || "clear"} />
                <span className="text-sm text-ink/56">Language: {conversation.state?.last_language || client.last_language || "english"}</span>
                <span className="text-sm text-ink/56">Focus: {conversation.state?.sales_session?.current_focus || client.current_focus || "idle"}</span>
              </div>
              <div className="max-h-[680px] space-y-3 overflow-y-auto pr-2">
                {messages.map((message, index) => (
                  <article
                    key={`${message.created_at || "message"}-${index}`}
                    className={clsx(
                      "max-w-[88%] rounded-[24px] px-4 py-3 text-sm leading-6 shadow-sm",
                      message.role === "user"
                        ? "mr-auto bg-white"
                        : "ml-auto bg-[linear-gradient(135deg,#1d2940,#324765)] text-white"
                    )}
                  >
                    <div className={clsx("text-[11px] uppercase tracking-[0.18em]", message.role === "user" ? "text-ink/42" : "text-white/55")}>
                      {message.role === "user" ? "Client" : "Business"}
                    </div>
                    <div className="mt-2 whitespace-pre-wrap">{message.content}</div>
                    <div className={clsx("mt-2 text-[11px]", message.role === "user" ? "text-ink/44" : "text-white/48")}>{formatTime(message.created_at)}</div>
                  </article>
                ))}
                {!messages.length && !conversationQuery.isLoading ? <InlineNotice>No conversation messages yet for this client.</InlineNotice> : null}
              </div>
            </>
          ) : null}
        </Panel>

        <Panel title="Operator controls" subtitle="Take over the thread, send a message, or inspect the linked agreements.">
          {sendMutation.error ? <InlineNotice tone="error">{sendMutation.error.message}</InlineNotice> : null}
          {overrideMutation.error ? <InlineNotice tone="error">{overrideMutation.error.message}</InlineNotice> : null}
          <div className="space-y-5">
            {providerBrief ? <ProviderBriefPanel providerBrief={providerBrief} phone={selectedPhone} accessToken={accessToken} /> : null}

            <div className="rounded-[24px] border border-ink/8 bg-sand/45 px-4 py-4">
              <div className="text-[11px] uppercase tracking-[0.22em] text-ink/45">Manual override</div>
              <div className="mt-2 text-sm leading-6 text-ink/68">
                {manualOverride.active
                  ? `The AI is paused for this client. Updated by ${manualOverride.updated_by || "an operator"}.`
                  : "The AI is active. Take over when you want operator-led messaging."}
              </div>
              <div className="mt-4 flex gap-3">
                <ActionButton
                  type="button"
                  onClick={() => overrideMutation.mutate({ active: !manualOverride.active, note: manualOverride.active ? "Returned to AI from workspace." : "Manual takeover enabled from workspace." })}
                  disabled={!selectedPhone || overrideMutation.isPending}
                >
                  {manualOverride.active ? "Return to AI" : "Take over"}
                </ActionButton>
              </div>
            </div>

            <div>
              <Field label="Send message from WhatsApp handle" hint="The outgoing message is sent from the business WhatsApp number and recorded in the thread.">
                <textarea rows={6} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Write the manual message to send to the client." />
              </Field>
              <div className="mt-3">
                <ActionButton type="button" onClick={() => sendMutation.mutate()} disabled={!selectedPhone || !draft.trim() || sendMutation.isPending}>
                  {sendMutation.isPending ? "Sending..." : "Send manual message"}
                </ActionButton>
              </div>
            </div>

            <div>
              {Object.keys(clientIntelligence).length ? (
                <div className="mb-5 rounded-[24px] border border-ink/8 bg-sand/45 px-4 py-4">
                  <div className="text-[11px] uppercase tracking-[0.22em] text-ink/45">Client intelligence</div>
                  {(clientIntelligence.service_provider_cautions || []).length ? (
                    <div className="mt-3 space-y-2">
                      {(clientIntelligence.service_provider_cautions || []).map((item) => (
                        <div key={item} className="rounded-[16px] border border-[#ecd6ab] bg-[#fff7e4] px-3 py-3 text-sm leading-6 text-[#8f6111]">
                          {item}
                        </div>
                      ))}
                    </div>
                  ) : null}
                  {(clientIntelligence.learned_advantages || []).length ? (
                    <div className="mt-4 space-y-2">
                      {(clientIntelligence.learned_advantages || []).map((item) => (
                        <div key={item} className="rounded-[16px] bg-white px-3 py-3 text-sm leading-6 text-ink/72">
                          {item}
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div className="mb-3 text-[11px] uppercase tracking-[0.22em] text-ink/45">Linked agreements</div>
              <div className="space-y-3">
                {agreements.map((agreement) => (
                  <div key={agreement.agreement_id} className="rounded-[24px] border border-ink/8 bg-white px-4 py-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <div className="text-sm font-semibold">{agreement.agreement_id}</div>
                        <div className="mt-1 text-xs text-ink/46">Version {agreement.current_version} • {formatTime(agreement.updated_at)}</div>
                      </div>
                      <StatusBadge value={agreement.state} />
                    </div>
                    <p className="mt-3 text-sm leading-6 text-ink/68">{agreement.contract_summary || "No contract summary yet."}</p>
                    {(agreement.evidence_summary?.unsigned_promises || []).length ? (
                      <div className="mt-3 space-y-2">
                        {(agreement.evidence_summary.unsigned_promises || []).map((item) => (
                          <div key={item} className="rounded-[16px] border border-[#ecd6ab] bg-[#fff7e4] px-3 py-3 text-sm leading-6 text-[#8f6111]">
                            {item}
                          </div>
                        ))}
                      </div>
                    ) : null}
                    <div className="mt-3 flex items-center justify-between">
                      <div className="text-xs font-semibold uppercase tracking-[0.16em] text-ink/48">{agreement.contract_ready ? "Contract ready" : "Needs clarification"}</div>
                      {agreement.contract_link ? (
                        <ActionButton tone="secondary" type="button" onClick={() => window.open(agreement.contract_link, "_blank", "noopener,noreferrer,width=1120,height=860")}>
                          Open contract
                        </ActionButton>
                      ) : null}
                    </div>
                  </div>
                ))}
                {!agreements.length ? <InlineNotice>No linked agreements for this client yet.</InlineNotice> : null}
              </div>
            </div>

            <div>
              <div className="mb-3 text-[11px] uppercase tracking-[0.22em] text-ink/45">Media evidence</div>
              <div className="space-y-3">
                {mediaAssets.map((asset) => (
                  <div key={asset.asset_id} className="rounded-[24px] border border-ink/8 bg-white px-4 py-4">
                    <div className="flex items-center justify-between gap-3">
                      <div className="text-sm font-semibold">{asset.label || asset.kind}</div>
                      <div className="text-xs uppercase tracking-[0.16em] text-ink/46">{asset.kind}</div>
                    </div>
                    <div className="mt-2 text-sm leading-6 text-ink/68">{asset.analysis_summary || asset.caption || "No extracted summary."}</div>
                  </div>
                ))}
                {!mediaAssets.length ? <InlineNotice>No client media has been recorded yet.</InlineNotice> : null}
              </div>
            </div>

            <div>
              <div className="mb-3 text-[11px] uppercase tracking-[0.22em] text-ink/45">Change orders</div>
              <div className="space-y-3">
                {changeOrders.map((row) => (
                  <div key={row.change_order_id} className="rounded-[24px] border border-ink/8 bg-white px-4 py-4">
                    <div className="flex items-center justify-between gap-3">
                      <div className="text-sm font-semibold">{row.change_order_id}</div>
                      <StatusBadge value={row.status} />
                    </div>
                    <div className="mt-2 text-sm leading-6 text-ink/68">{row.message || "No change-order summary."}</div>
                    {row.contract_link ? (
                      <div className="mt-3">
                        <ActionButton tone="secondary" type="button" onClick={() => window.open(row.contract_link, "_blank", "noopener,noreferrer,width=1120,height=860")}>
                          Open change order
                        </ActionButton>
                      </div>
                    ) : null}
                  </div>
                ))}
                {!changeOrders.length ? <InlineNotice>No change orders for this client yet.</InlineNotice> : null}
              </div>
            </div>
          </div>
        </Panel>
      </div>
    </>
  );
}

function truncate(value) {
  const text = String(value || "").trim();
  if (text.length <= 96) return text;
  return `${text.slice(0, 93)}...`;
}

function formatTime(value) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}
