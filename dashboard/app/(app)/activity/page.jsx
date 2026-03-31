"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ActionButton, DataTable, Field, FilterBar, InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function ActivityPage() {
  const { accessToken, user } = useAuthStore();
  const [filters, setFilters] = useState({ business_id: "", phone: "" });

  const businessesQuery = useQuery({
    queryKey: ["activity-businesses"],
    queryFn: () => apiRequest("/api/admin/businesses", { token: accessToken }),
    enabled: user?.role === "superadmin" && !!accessToken
  });

  const query = useQuery({
    queryKey: ["activity", filters],
    queryFn: () =>
      apiRequest(`/api/admin/activity?business_id=${encodeURIComponent(filters.business_id)}&phone=${encodeURIComponent(filters.phone)}`, {
        token: accessToken
      }),
    enabled: user?.role === "superadmin" && !!accessToken && !!filters.business_id
  });

  const data = query.data || {};
  const counts = useMemo(
    () => ({
      traces: data.agent_traces?.length || 0,
      events: data.events?.length || 0,
      automations: data.automation_runs?.length || 0
    }),
    [data.agent_traces?.length, data.automation_runs?.length, data.events?.length]
  );

  if (user?.role !== "superadmin") {
    return <Panel title="Restricted">Activity inspection is available to superadmins only.</Panel>;
  }

  return (
    <>
      <PageHeader
        eyebrow="Activity"
        title="Trace, event, and automation inspection"
        description="Inspect operational history for a specific tenant or phone number. This view reads directly from agent traces, interaction events, and automation logs."
        action={
          <ActionButton tone="secondary" type="button" disabled={!filters.business_id} onClick={() => query.refetch()}>
            Refresh activity
          </ActionButton>
        }
      />
      <div className="grid gap-4 md:grid-cols-3">
        <MiniStat label="Agent traces" value={counts.traces} />
        <MiniStat label="Interaction events" value={counts.events} />
        <MiniStat label="Automation runs" value={counts.automations} />
      </div>
      <Panel title="Filter activity" subtitle="Pick a business first, then optionally narrow the logs to one phone number.">
        <FilterBar>
          <Field label="Business">
            <select value={filters.business_id} onChange={(e) => setFilters((state) => ({ ...state, business_id: e.target.value }))}>
              <option value="">Select business</option>
              {(businessesQuery.data || []).map((business) => (
                <option key={business.business_id} value={business.business_id}>
                  {business.name} ({business.business_id})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Phone">
            <input placeholder="+919999999999" value={filters.phone} onChange={(e) => setFilters((state) => ({ ...state, phone: e.target.value }))} />
          </Field>
        </FilterBar>
      </Panel>
      {!filters.business_id ? <InlineNotice>Select a business to load activity.</InlineNotice> : null}
      {query.isLoading ? <LoadingBlock label="Loading activity..." /> : null}
      {query.error ? <InlineNotice tone="error">{query.error.message}</InlineNotice> : null}
      <div className="grid gap-6">
        <Panel title="Agent traces" subtitle="Prompting, strategy, and analysis emitted by the agent runtime.">
          <DataTable
            columns={[
              { key: "phone", label: "Phone" },
              { key: "role", label: "Role" },
              { key: "message", label: "Message" },
              { key: "created_at", label: "Created" }
            ]}
            rows={data.agent_traces || []}
            emptyTitle="No agent traces found."
            emptyDescription="This tenant has no matching trace rows for the current filters."
          />
        </Panel>
        <Panel title="Interaction events" subtitle="State transitions, negotiation changes, and other tracked workflow events.">
          <DataTable
            columns={[
              { key: "kind", label: "Kind" },
              { key: "phone", label: "Phone" },
              { key: "created_at", label: "Created" },
              { key: "payload", label: "Payload", render: (row) => <pre className="max-w-[420px] whitespace-pre-wrap text-xs text-ink/68">{JSON.stringify(row.payload || {}, null, 2)}</pre> }
            ]}
            rows={data.events || []}
            emptyTitle="No interaction events found."
          />
        </Panel>
        <Panel title="Automation runs" subtitle="Reminder and follow-up activity executed by the automation engine.">
          <DataTable
            columns={[
              { key: "phone", label: "Phone" },
              { key: "status", label: "Status" },
              { key: "action", label: "Action" },
              { key: "created_at", label: "Created" }
            ]}
            rows={data.automation_runs || []}
            emptyTitle="No automation runs found."
          />
        </Panel>
      </div>
    </>
  );
}
