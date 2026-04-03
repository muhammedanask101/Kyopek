"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Field, InlineNotice, MetricBarChart, MiniStat, PageHeader, Panel, TrendChart } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function AnalyticsPage() {
  const { accessToken, user } = useAuthStore();
  const isSuperadmin = user?.role === "superadmin";
  const [selectedBusinessId, setSelectedBusinessId] = useState("");

  const businessesQuery = useQuery({
    queryKey: ["analytics-businesses"],
    queryFn: () => apiRequest("/api/admin/businesses", { token: accessToken }),
    enabled: isSuperadmin && !!accessToken
  });

  const query = useQuery({
    queryKey: ["analytics-page", isSuperadmin, user?.business_id, selectedBusinessId],
    queryFn: () =>
      apiRequest(
        isSuperadmin ? (selectedBusinessId ? `/api/admin/analytics/${selectedBusinessId}` : "/api/admin/analytics") : "/api/business/performance",
        { token: accessToken }
      ),
    enabled: !!accessToken && !!user
  });

  const data = query.data || {};
  const overview = data.overview || {};
  const metrics = data.metrics || {};
  const evalMetrics = data.eval || metrics.eval || {};
  const distributionSource = useMemo(() => {
    if (isSuperadmin) {
      return selectedBusinessId ? metrics.segment_snapshot?.segment_counts || {} : overview.agreement_status_breakdown || {};
    }
    return metrics.segment_snapshot?.segment_counts || {};
  }, [isSuperadmin, metrics.segment_snapshot?.segment_counts, overview.agreement_status_breakdown, selectedBusinessId]);
  const distributionRows = Object.entries(distributionSource).map(([name, count]) => ({ name, count: Number(count) || 0 }));
  const volumeRows = data.agreement_volume_by_business || [];

  return (
    <>
      <PageHeader
        eyebrow="Analytics"
        title={isSuperadmin ? "Platform analytics and workflow velocity" : "Workspace performance analytics"}
        description="Agreement volume, signature conversion, and workflow-state distribution from the live analytics endpoints."
        action={
          isSuperadmin ? (
            <div className="min-w-[260px]">
              <Field label="Analytics scope">
                <select value={selectedBusinessId} onChange={(e) => setSelectedBusinessId(e.target.value)}>
                  <option value="">Platform-wide</option>
                  {(businessesQuery.data || []).map((business) => (
                    <option key={business.business_id} value={business.business_id}>
                      {business.name}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
          ) : null
        }
      />
      {query.error ? <InlineNotice tone="error">{query.error.message}</InlineNotice> : null}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        {isSuperadmin ? (
          <>
            <MiniStat label="Businesses" value={overview.businesses || 0} />
            <MiniStat label="Agreements" value={overview.agreements || 0} />
            <MiniStat label="Signed" value={overview.signed_agreements || 0} />
            <MiniStat label="Recent activity" value={overview.recent_activity_count || 0} />
          </>
        ) : (
          <>
            <MiniStat label="Close rate" value={formatPercent(evalMetrics.close_rate)} />
            <MiniStat label="Median turns" value={Number(evalMetrics.median_turns_to_signature || 0).toFixed(1)} />
            <MiniStat label="Unsigned promise rate" value={formatPercent(evalMetrics.unsigned_promise_rate)} />
            <MiniStat label="Dispute rate" value={formatPercent(evalMetrics.dispute_rate)} />
          </>
        )}
      </div>
      {!isSuperadmin ? (
        <div className="grid gap-4 md:grid-cols-3">
          <MiniStat label="Clarifications" value={evalMetrics.clarification_count || 0} />
          <MiniStat label="Amendment rate" value={formatPercent(evalMetrics.amendment_rate)} />
          <MiniStat label="Negotiation success" value={formatPercent(metrics.performance?.negotiation_success_rate ?? metrics.negotiation_success_rate)} />
        </div>
      ) : null}
      <div className="grid gap-6 xl:grid-cols-[1.18fr_0.82fr]">
        <Panel title="Agreement trendline" subtitle="Creation and signed outcomes over time.">
          <TrendChart data={data.agreement_trends || []} />
        </Panel>
        <Panel
          title={isSuperadmin && !selectedBusinessId ? "Platform workflow distribution" : "Current distribution"}
          subtitle={isSuperadmin && !selectedBusinessId ? "Agreement state mix across the platform." : "Distribution from the selected business or workspace."}
        >
          <MetricBarChart data={distributionRows} xKey="name" barKey="count" color="#b76a3a" />
        </Panel>
      </div>
      {isSuperadmin && !selectedBusinessId ? (
        <Panel title="Agreement volume by business" subtitle="The most active businesses by agreement count.">
          <MetricBarChart data={volumeRows.map((row) => ({ name: row.business_id, count: row.agreements }))} xKey="name" barKey="count" color="#243855" />
        </Panel>
      ) : null}
      <Panel title="Analytics payload" subtitle="Useful when validating the dashboard against the exact backend response.">
        <pre className="max-h-[420px] overflow-auto rounded-[24px] bg-[#1d273c] px-4 py-4 text-xs leading-6 text-white/88">
          {JSON.stringify(isSuperadmin && !selectedBusinessId ? overview : metrics, null, 2)}
        </pre>
      </Panel>
    </>
  );
}

function formatPercent(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "0%";
  }
  return `${Math.round(Number(value) * 100)}%`;
}
