"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ActionButton, DataTable, Field, FilterBar, InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

const workflowStates = ["discovery", "draft_created", "pending_contractor", "contractor_approved", "negotiation", "agreed", "confirmation_pending", "signed", "expired"];

export default function AgreementsPage() {
  const { accessToken, user } = useAuthStore();
  const isSuperadmin = user?.role === "superadmin";
  const [filters, setFilters] = useState({ business_id: "", state: "", date_from: "", date_to: "" });

  const businessesQuery = useQuery({
    queryKey: ["agreement-businesses"],
    queryFn: () => apiRequest("/api/admin/businesses", { token: accessToken }),
    enabled: isSuperadmin && !!accessToken
  });

  const agreementsQuery = useQuery({
    queryKey: ["agreements", isSuperadmin, user?.business_id, filters],
    queryFn: () =>
      apiRequest(buildAgreementPath({ isSuperadmin, filters }), {
        token: accessToken
      }),
    enabled: !!accessToken && !!user
  });

  const agreementRows = agreementsQuery.data || [];
  const stateSummary = useMemo(() => {
    return workflowStates.map((state) => ({
      state,
      count: agreementRows.filter((row) => row.state === state).length
    }));
  }, [agreementRows]);

  return (
    <>
      <PageHeader
        eyebrow="Agreements"
        title={isSuperadmin ? "Cross-tenant agreement pipeline" : "Agreement pipeline"}
        description="Filter live agreement workflow instances by state, date, and business. This view is tied directly to the backend workflow engine, not a separate dashboard-only model."
        action={
          <ActionButton tone="secondary" type="button" onClick={() => agreementsQuery.refetch()}>
            Refresh pipeline
          </ActionButton>
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <MiniStat label="Total loaded" value={agreementRows.length} />
        <MiniStat label="Pending provider" value={stateSummary.find((item) => item.state === "pending_contractor")?.count || 0} />
        <MiniStat label="Negotiation" value={stateSummary.find((item) => item.state === "negotiation")?.count || 0} />
        <MiniStat label="Signed" value={stateSummary.find((item) => item.state === "signed")?.count || 0} />
      </div>
      <Panel title="Filter the pipeline" subtitle="Use date and workflow-state filters to inspect the exact slice of the live agreement engine you need.">
        <FilterBar>
          {isSuperadmin ? (
            <Field label="Business">
              <select value={filters.business_id} onChange={(e) => setFilters((state) => ({ ...state, business_id: e.target.value }))}>
                <option value="">All businesses</option>
                {(businessesQuery.data || []).map((business) => (
                  <option key={business.business_id} value={business.business_id}>
                    {business.name}
                  </option>
                ))}
              </select>
            </Field>
          ) : null}
          <Field label="Workflow state">
            <select value={filters.state} onChange={(e) => setFilters((state) => ({ ...state, state: e.target.value }))}>
              <option value="">All states</option>
              {workflowStates.map((state) => (
                <option key={state} value={state}>
                  {state.replaceAll("_", " ")}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Date from">
            <input type="date" value={filters.date_from} onChange={(e) => setFilters((state) => ({ ...state, date_from: e.target.value }))} />
          </Field>
          <Field label="Date to">
            <input type="date" value={filters.date_to} onChange={(e) => setFilters((state) => ({ ...state, date_to: e.target.value }))} />
          </Field>
        </FilterBar>
      </Panel>
      <Panel title="Agreement workflow instances" subtitle="Every row reflects the backend agreement document plus current state-machine position.">
        {agreementsQuery.isLoading ? <LoadingBlock label="Loading agreements..." /> : null}
        {agreementsQuery.error ? <InlineNotice tone="error">{agreementsQuery.error.message}</InlineNotice> : null}
        <DataTable
          columns={[
            { key: "business_id", label: "Business" },
            { key: "agreement_id", label: "Agreement" },
            { key: "client_phone", label: "Client" },
            { key: "service_provider_phone", label: "Service provider", render: (row) => row.service_provider_phone || row.contractor_phone || "-" },
            { key: "state", label: "State", render: (row) => <StatusBadge value={row.state} /> },
            { key: "current_version", label: "Version" },
            { key: "negotiation_rounds", label: "Rounds" },
            {
              key: "contract_ready",
              label: "Contract",
              render: (row) => (
                <div className="space-y-2">
                  <StatusBadge value={row.contract_ready ? "clear" : "attention"} />
                  <div className="text-xs text-ink/55">
                    {row.contract_pending_items?.length ? `${row.contract_pending_items.length} unresolved` : "Ready for signing"}
                  </div>
                </div>
              )
            },
            {
              key: "contract_link",
              label: "Review",
              render: (row) =>
                row.contract_link ? (
                  <ActionButton tone="secondary" type="button" onClick={() => window.open(row.contract_link, "_blank", "noopener,noreferrer,width=1120,height=860")}>
                    Open contract
                  </ActionButton>
                ) : (
                  <span className="text-xs text-ink/48">Available after confirmation</span>
                )
            },
            { key: "updated_at", label: "Last updated" }
          ]}
          rows={agreementRows}
          emptyTitle="No agreements matched these filters."
          emptyDescription="Try widening the date range or clearing the workflow-state filter."
        />
      </Panel>
    </>
  );
}

function buildAgreementPath({ isSuperadmin, filters }) {
  const params = new URLSearchParams();
  if (filters.business_id && isSuperadmin) params.set("business_id", filters.business_id);
  if (filters.state) params.set("state", filters.state);
  if (filters.date_from) params.set("date_from", filters.date_from);
  if (filters.date_to) params.set("date_to", filters.date_to);
  const base = isSuperadmin ? "/api/admin/agreements" : "/api/business/agreements";
  const query = params.toString();
  return query ? `${base}?${query}` : base;
}
