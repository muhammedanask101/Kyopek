"use client";

import { useQuery } from "@tanstack/react-query";

import { InlineNotice, LoadingBlock, MetricBarChart, MiniStat, PageHeader, Panel, StatCard, StatusBadge, TrendChart } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function OverviewPage() {
  const { accessToken, user } = useAuthStore();
  const isSuperadmin = user?.role === "superadmin";

  const overviewQuery = useQuery({
    queryKey: ["overview", isSuperadmin, user?.business_id],
    queryFn: () => apiRequest(isSuperadmin ? "/api/admin/overview" : "/api/business/me", { token: accessToken }),
    enabled: !!accessToken && !!user
  });

  const analyticsQuery = useQuery({
    queryKey: ["overview-analytics", isSuperadmin, user?.business_id],
    queryFn: () => apiRequest(isSuperadmin ? "/api/admin/analytics" : "/api/business/performance", { token: accessToken }),
    enabled: !!accessToken && !!user
  });

  const usageQuery = useQuery({
    queryKey: ["overview-usage", isSuperadmin, user?.business_id],
    queryFn: () => apiRequest(isSuperadmin ? "/api/admin/usage" : "/api/business/settings", { token: accessToken }),
    enabled: !!accessToken && !!user
  });

  const overview = overviewQuery.data || {};
  const analytics = analyticsQuery.data || {};
  const usage = usageQuery.data || {};
  const businessSummary = overview.summary || {};
  const metrics = analytics.metrics || {};
  const workflowHealth = businessSummary.workflow_health || {};
  const agreementStates = Object.entries((isSuperadmin ? overview.agreement_status_breakdown : workflowHealth.state_breakdown) || {}).map(([name, count]) => ({
    name,
    count
  }));
  const trendData = analytics.agreement_trends || [];
  const insightRows = analytics.insights || [];

  return (
    <>
      <PageHeader
        eyebrow={isSuperadmin ? "Superadmin overview" : "Workspace overview"}
        title={isSuperadmin ? "Agreement execution across every tenant" : overview.name || "Contract worker workspace"}
        description={
          isSuperadmin
            ? "See which businesses are active, where agreements are stalling, and how signing throughput is moving across the platform."
            : "Track the active workflow, contract worker approvals, and negotiation volume for this workspace without leaving the live runtime data."
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <StatCard label={isSuperadmin ? "Businesses" : "Total agreements"} value={isSuperadmin ? overview.businesses || 0 : metrics.total_agreements || businessSummary.agreement_count || 0} hint={isSuperadmin ? `${overview.active_businesses || 0} currently active` : `${businessSummary.active_agreements || 0} still open`} tone="accent" />
        <StatCard label={isSuperadmin ? "Signed agreements" : "Signed"} value={isSuperadmin ? overview.signed_agreements || 0 : businessSummary.signed_agreements || 0} hint="Fully completed workflow outcomes" />
        <StatCard label={isSuperadmin ? "Contract workers" : "Plan"} value={isSuperadmin ? overview.contractors || 0 : overview.subscription?.plan || "basic"} hint={isSuperadmin ? "Distinct phones participating in agreements" : `${overview.subscription?.status || "trialing"} subscription`} tone="warm" />
        <StatCard label={isSuperadmin ? "Recent activity" : "Workflow risk"} value={isSuperadmin ? overview.recent_activity_count || 0 : workflowHealth.stalled || 0} hint={isSuperadmin ? "Tracked runtime events" : "Agreements needing movement"} />
      </div>
      {overviewQuery.isLoading || analyticsQuery.isLoading || usageQuery.isLoading ? <LoadingBlock label="Loading overview..." /> : null}
      {overviewQuery.error ? <InlineNotice tone="error">{overviewQuery.error.message}</InlineNotice> : null}
      {analyticsQuery.error ? <InlineNotice tone="error">{analyticsQuery.error.message}</InlineNotice> : null}
      {usageQuery.error ? <InlineNotice tone="error">{usageQuery.error.message}</InlineNotice> : null}
      <div className="grid gap-6 xl:grid-cols-[1.2fr_0.8fr]">
        <Panel title="Agreement movement" subtitle="Daily agreement creation and signed outcomes from the live analytics pipeline.">
          <TrendChart data={trendData} />
        </Panel>
        <Panel title="Workflow state mix" subtitle="Where agreements currently sit inside the workflow engine.">
          <MetricBarChart data={agreementStates} xKey="name" barKey="count" color="#243855" />
        </Panel>
      </div>
      <div className="grid gap-6 xl:grid-cols-[0.95fr_1.05fr]">
        <Panel title="Current posture" subtitle="Fast read on the most relevant execution signals.">
          <div className="grid gap-3 md:grid-cols-2">
            {(isSuperadmin
              ? [
                  ["Active businesses", overview.active_businesses || 0],
                  ["Recent activity", overview.recent_activity_count || 0],
                  ["Messages", usage.messages || 0],
                  ["Agreements", usage.agreements || 0]
                ]
              : [
                  ["Agreement backlog", businessSummary.active_agreements || 0],
                  ["Pending contractor", (workflowHealth.state_breakdown || {}).pending_contractor || 0],
                  ["Negotiation", (workflowHealth.state_breakdown || {}).negotiation || 0],
                  ["WhatsApp number", overview.whatsapp_number || "-"]
                ]
            ).map(([label, value]) => (
              <MiniStat key={label} label={label} value={value} />
            ))}
          </div>
        </Panel>
        <Panel title="State detail" subtitle="Agreement distribution by current workflow state.">
          <div className="flex flex-wrap gap-3">
            {agreementStates.map((row) => (
              <div key={row.name} className="min-w-[170px] rounded-[22px] border border-white/80 bg-sand/60 px-4 py-4">
                <StatusBadge value={row.name} />
                <div className="mt-3 text-3xl font-semibold text-ink">{row.count}</div>
              </div>
            ))}
            {!agreementStates.length ? <InlineNotice>No active workflow states yet.</InlineNotice> : null}
          </div>
        </Panel>
      </div>
      <Panel title="Operational insights" subtitle="Generated signals and observations based on recent agreement activity.">
        <div className="grid gap-3">
          {insightRows.map((item, index) => (
            <div key={`${item.message || "insight"}-${index}`} className="rounded-[22px] border border-white/80 bg-sand/55 px-4 py-4 text-sm leading-6 text-ink/75">
              {item.message || JSON.stringify(item)}
            </div>
          ))}
          {!insightRows.length ? <InlineNotice>No generated insights yet.</InlineNotice> : null}
        </div>
      </Panel>
    </>
  );
}
