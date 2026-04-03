"use client";

import { useState } from "react";

import { ActionButton, InlineNotice, MiniStat, StatusBadge } from "@/components/ui";
import { apiBase } from "@/lib/api";

export default function ProviderBriefPanel({ providerBrief, phone, accessToken }) {
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState("");

  if (!providerBrief) {
    return null;
  }

  const client = providerBrief.client || {};
  const agreement = providerBrief.agreement || {};
  const terms = providerBrief.terms || {};
  const clarity = providerBrief.clarity || {};
  const guidance = providerBrief.guidance || {};
  const evidence = providerBrief.evidence || {};
  const requirements = providerBrief.requirements || {};
  const responsibilities = clarity.responsibilities || {};
  const progressionRisk = clarity.progression_risk || {};

  async function downloadBrief() {
    if (!phone || !accessToken) return;
    setDownloading(true);
    setError("");
    try {
      const response = await fetch(`${apiBase}/api/business/clients/${encodeURIComponent(phone)}/brief/download`, {
        headers: {
          Authorization: `Bearer ${accessToken}`
        }
      });
      if (!response.ok) {
        const text = await response.text();
        throw new Error(text || "Failed to download the provider brief.");
      }
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename=\"?([^"]+)\"?/i);
      link.href = url;
      link.download = match?.[1] || "provider-brief.md";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || "Failed to download the provider brief.");
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="mb-5 rounded-[28px] border border-ink/8 bg-[linear-gradient(180deg,#fffdf8_0%,#f5efe2_100%)] px-4 py-4 shadow-[0_20px_50px_-36px_rgba(20,31,45,0.55)]">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="text-[11px] uppercase tracking-[0.24em] text-ink/45">Provider brief</div>
          <div className="mt-2 text-lg font-semibold text-ink">Clear work brief for the service provider</div>
          <div className="mt-2 max-w-2xl text-sm leading-6 text-ink/66">
            {clarity.summary || "This brief consolidates the client's requirements, current deal terms, clarity blockers, and evidence into one operational view."}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <StatusBadge value={agreement.state || client.workflow_stage || "clear"} />
          <ActionButton type="button" tone="secondary" onClick={downloadBrief} disabled={downloading || !phone || !accessToken}>
            {downloading ? "Preparing brief..." : "Download brief"}
          </ActionButton>
        </div>
      </div>

      {error ? <div className="mt-4"><InlineNotice tone="error">{error}</InlineNotice></div> : null}

      <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <MiniStat label="Agreement" value={agreement.agreement_id || "No active deal"} />
        <MiniStat label="Version" value={agreement.current_version || 0} />
        <MiniStat label="Ready to sign" value={clarity.ready_for_signing ? "Yes" : "No"} />
        <MiniStat label="Unsigned promises" value={evidence.summary?.unsigned_promise_count || 0} />
      </div>

      <div className="mt-5 grid gap-4 xl:grid-cols-2">
        <BriefCard title="Client context">
          <KeyValueList
            items={[
              ["Phone", client.phone],
              ["Language style", client.language_style],
              ["Workflow stage", client.workflow_stage],
              ["Current focus", client.current_focus],
              ["Responsiveness", client.responsiveness],
              ["Negotiation style", client.negotiation_style]
            ]}
          />
          <div className="mt-4">
            <SubtleLabel>Client profile</SubtleLabel>
            <TagList items={flattenObject(guidance.client_profile)} empty="No extra client profile signals yet." />
          </div>
        </BriefCard>

        <BriefCard title="Operational requirements">
          <KeyValueList items={objectEntries(requirements)} />
          <div className="mt-4">
            <SubtleLabel>Helpful client signals</SubtleLabel>
            <TagList items={guidance.learned_advantages || []} empty="No additional helpful client signals yet." tone="neutral" />
          </div>
        </BriefCard>

        <BriefCard title="Current deal terms">
          <KeyValueList items={objectEntries(terms)} />
          <div className="mt-4">
            <SubtleLabel>Amendments</SubtleLabel>
            <TagList items={(providerBrief.amendments || []).map((item) => item.summary)} empty="No amendments yet." tone="neutral" />
          </div>
        </BriefCard>

        <BriefCard title="Clarity and dispute prevention">
          {clarity.headline ? <div className="rounded-[18px] bg-white px-4 py-3 text-sm leading-6 text-ink/76">{clarity.headline}</div> : null}
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            <FlagGroup title="Pending items" items={clarity.pending_items} empty="No pending clarity blockers." />
            <FlagGroup title="Next questions" items={clarity.next_questions || progressionRisk.top_questions} empty="No follow-up clarification questions." />
            <FlagGroup title="Ambiguity flags" items={clarity.ambiguity_flags} empty="No ambiguity flags." />
            <FlagGroup title="Assumption flags" items={clarity.assumption_flags} empty="No assumption flags." />
          </div>
        </BriefCard>

        <BriefCard title="Responsibilities and exclusions">
          <FlagGroup title="Service provider" items={responsibilities.service_provider} empty="No explicit provider responsibilities captured yet." tone="neutral" />
          <FlagGroup title="Client" items={responsibilities.client} empty="No explicit client responsibilities captured yet." tone="neutral" />
          <FlagGroup title="Shared dependencies" items={responsibilities.shared_dependencies} empty="No shared dependencies captured yet." tone="warning" />
          <FlagGroup title="Exclusions" items={responsibilities.exclusions} empty="No exclusions captured yet." tone="warning" />
        </BriefCard>

        <BriefCard title="Evidence and provider cautions">
          <div className="grid gap-3 md:grid-cols-2">
            <FlagGroup title="Provider cautions" items={guidance.service_provider_cautions} empty="No provider caution flags." tone="warning" />
            <FlagGroup title="Unsigned promises" items={evidence.unsigned_promises} empty="No unsigned promises detected." tone="warning" />
          </div>
          <div className="mt-4">
            <SubtleLabel>Media summaries</SubtleLabel>
            <TagList items={(evidence.media_summaries || []).map((item) => `${item.label || item.kind}: ${item.summary || "Shared"}`)} empty="No client media summaries yet." tone="neutral" />
          </div>
          <div className="mt-4 grid gap-3 md:grid-cols-3">
            <MiniStat label="Evidence entries" value={evidence.summary?.entries || 0} />
            <MiniStat label="Media items" value={evidence.summary?.media_count || 0} />
            <MiniStat label="Change orders" value={evidence.summary?.change_order_count || 0} />
          </div>
        </BriefCard>
      </div>
    </div>
  );
}

function BriefCard({ title, children }) {
  return (
    <div className="rounded-[22px] border border-white/80 bg-white/88 px-4 py-4">
      <div className="text-sm font-semibold text-ink">{title}</div>
      <div className="mt-3 space-y-3">{children}</div>
    </div>
  );
}

function SubtleLabel({ children }) {
  return <div className="mb-2 text-[11px] uppercase tracking-[0.18em] text-ink/44">{children}</div>;
}

function KeyValueList({ items }) {
  const rows = (items || []).filter(([, value]) => hasValue(value));
  if (!rows.length) {
    return <InlineNotice>No clear data has been extracted yet.</InlineNotice>;
  }
  return (
    <div className="space-y-2">
      {rows.map(([label, value]) => (
        <div key={label} className="rounded-[16px] bg-sand/45 px-3 py-3">
          <div className="text-[11px] uppercase tracking-[0.16em] text-ink/44">{label}</div>
          <div className="mt-1 text-sm leading-6 text-ink/76">{renderValue(value)}</div>
        </div>
      ))}
    </div>
  );
}

function FlagGroup({ title, items, empty, tone = "warning" }) {
  return (
    <div>
      <SubtleLabel>{title}</SubtleLabel>
      <TagList items={items} empty={empty} tone={tone} />
    </div>
  );
}

function TagList({ items, empty, tone = "warning" }) {
  const rows = (items || []).filter((item) => hasValue(item));
  if (!rows.length) {
    return <InlineNotice>{empty}</InlineNotice>;
  }
  const palette =
    tone === "neutral"
      ? "rounded-[16px] bg-white px-3 py-3 text-sm leading-6 text-ink/72"
      : "rounded-[16px] border border-[#ecd6ab] bg-[#fff7e4] px-3 py-3 text-sm leading-6 text-[#8f6111]";
  return (
    <div className="space-y-2">
      {rows.map((item, index) => (
        <div key={`${String(item)}-${index}`} className={palette}>
          {renderValue(item)}
        </div>
      ))}
    </div>
  );
}

function objectEntries(payload) {
  return Object.entries(payload || {}).map(([key, value]) => [key.replaceAll("_", " "), value]);
}

function flattenObject(payload) {
  return Object.entries(payload || {})
    .filter(([, value]) => hasValue(value))
    .map(([key, value]) => `${key.replaceAll("_", " ")}: ${renderValue(value)}`);
}

function renderValue(value) {
  if (Array.isArray(value)) return value.filter(hasValue).join(", ") || "-";
  if (value && typeof value === "object") return Object.entries(value).map(([key, item]) => `${key}: ${renderValue(item)}`).join(", ");
  if (value === null || value === undefined || value === "") return "-";
  return String(value);
}

function hasValue(value) {
  if (Array.isArray(value)) return value.some(hasValue);
  if (value && typeof value === "object") return Object.values(value).some(hasValue);
  return value !== null && value !== undefined && String(value).trim() !== "";
}
