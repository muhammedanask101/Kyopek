"use client";

import { useQuery } from "@tanstack/react-query";

import { InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel, StatCard, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function OverviewPage() {
  const token = useAuthStore((state) => state.accessToken);

  const projectsQuery = useQuery({
    queryKey: ["v2-overview-projects", token],
    queryFn: () => apiRequest("/api/v2/reviewer/projects", { token }),
    enabled: !!token
  });

  const projects = projectsQuery.data || [];
  const approved = projects.filter((row) => row.reviewer_status === "approved").length;
  const awaitingClient = projects.filter((row) => row.handoff_status === "awaiting_client").length;
  const matched = projects.filter((row) => row.handoff_status === "matched").length;
  const blocked = projects.filter((row) => (row.pending_items || []).length > 0).length;

  const groupedByStatus = Array.from(
    projects.reduce((acc, row) => {
      acc.set(row.status, (acc.get(row.status) || 0) + 1);
      return acc;
    }, new Map())
  );

  return (
    <>
      <PageHeader
        eyebrow="Platform Pulse"
        title="Design-to-build runtime health"
        description="See how many projects are still being shaped, how many packages cleared review, and where client or contractor handoff is getting stuck."
      />
      {projectsQuery.isLoading ? <LoadingBlock label="Loading platform pulse..." /> : null}
      {projectsQuery.error ? <InlineNotice tone="error">{projectsQuery.error.message}</InlineNotice> : null}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Active projects" value={projects.length} hint="Current reviewer-visible pipeline" tone="accent" />
        <StatCard label="Reviewer approved" value={approved} hint="Ready for explicit client go-ahead" />
        <StatCard label="Awaiting client" value={awaitingClient} hint="Approved packages pending client approval" tone="warm" />
        <StatCard label="Matched" value={matched} hint="Client signed and contractor accepted" />
      </div>
      <div className="grid gap-6 xl:grid-cols-[0.92fr_1.08fr]">
        <Panel title="Current posture" subtitle="Fast read on the most useful operational signals.">
          <div className="grid gap-3 md:grid-cols-2">
            <MiniStat label="Checklist blocked" value={blocked} />
            <MiniStat label="In review" value={projects.filter((row) => row.reviewer_status === "pending").length} />
            <MiniStat label="Client approved" value={projects.filter((row) => row.client_approval_status === "approved").length} />
            <MiniStat label="Countered" value={projects.filter((row) => row.handoff_status === "contractor_countered").length} />
          </div>
        </Panel>
        <Panel title="Status mix" subtitle="Where projects currently sit in the runtime.">
          <div className="flex flex-wrap gap-3">
            {groupedByStatus.map(([status, count]) => (
              <div key={status} className="min-w-[170px] rounded-[22px] border border-white/80 bg-sand/60 px-4 py-4">
                <StatusBadge value={status} />
                <div className="mt-3 text-3xl font-semibold text-ink">{count}</div>
              </div>
            ))}
            {!groupedByStatus.length ? <InlineNotice>No projects have entered the reviewer runtime yet.</InlineNotice> : null}
          </div>
        </Panel>
      </div>
      <Panel title="Attention points" subtitle="Projects with the most obvious blockers in the current deterministic review gate.">
        <div className="space-y-3">
          {projects
            .filter((row) => (row.pending_items || []).length)
            .slice(0, 8)
            .map((row) => (
              <div key={row.project_id} className="rounded-[22px] border border-white/80 bg-white/78 px-4 py-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="font-semibold text-ink">{row.title}</div>
                  <StatusBadge value={row.reviewer_status} />
                </div>
                <div className="mt-2 text-sm text-ink/60">{row.location}</div>
                <div className="mt-2 text-sm leading-6 text-ink/68">{row.pending_items[0]}</div>
              </div>
            ))}
          {!projects.some((row) => (row.pending_items || []).length) ? <InlineNotice tone="success">No deterministic review blockers are currently flagged.</InlineNotice> : null}
        </div>
      </Panel>
    </>
  );
}
