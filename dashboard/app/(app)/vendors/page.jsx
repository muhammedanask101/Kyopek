"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Field, InlineNotice, MiniStat, PageHeader, Panel, StatusBadge, DataTable, LoadingBlock } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function ContractWorkersPage() {
  const { accessToken, user } = useAuthStore();
  const isSuperadmin = user?.role === "superadmin";
  const [businessId, setBusinessId] = useState("");

  const businessesQuery = useQuery({
    queryKey: ["vendor-businesses"],
    queryFn: () => apiRequest("/api/admin/businesses", { token: accessToken }),
    enabled: isSuperadmin && !!accessToken
  });

  const query = useQuery({
    queryKey: ["vendors", isSuperadmin, user?.business_id, businessId],
    queryFn: () => apiRequest(isSuperadmin ? buildVendorPath(businessId) : "/api/business/vendors", { token: accessToken }),
    enabled: !!accessToken && !!user
  });

  const rows = query.data || [];
  const summary = useMemo(
    () =>
      rows.reduce(
        (accumulator, row) => {
          accumulator.total += 1;
          accumulator.awaiting += row.activity?.awaiting_contractor || 0;
          accumulator.confirmation += row.activity?.confirmation_pending || 0;
          accumulator.queued += row.activity?.queued_notifications || 0;
          return accumulator;
        },
        { total: 0, awaiting: 0, confirmation: 0, queued: 0 }
      ),
    [rows]
  );

  return (
    <>
      <PageHeader
        eyebrow="Contract workers"
        title="Contract worker operations and response queues"
        description="Track who is waiting on approvals, where confirmation is backing up, and which workspaces need contractor attention."
        action={
          isSuperadmin ? (
            <div className="min-w-[260px]">
              <Field label="Business scope">
                <select value={businessId} onChange={(e) => setBusinessId(e.target.value)}>
                  <option value="">All businesses</option>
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
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <MiniStat label="Visible workers" value={summary.total} />
        <MiniStat label="Awaiting contractor" value={summary.awaiting} />
        <MiniStat label="Confirmation pending" value={summary.confirmation} />
        <MiniStat label="Queued notifications" value={summary.queued} />
      </div>
      <Panel title="Contract worker activity" subtitle="Every row ties back to the live agreement workload and provider response signal for that business.">
        {query.isLoading ? <LoadingBlock label="Loading contract worker activity..." /> : null}
        {query.error ? <InlineNotice tone="error">{query.error.message}</InlineNotice> : null}
        <DataTable
          columns={[
            { key: "business_name", label: "Business" },
            { key: "vendor_phone", label: "Contract worker phone" },
            { key: "whatsapp_number", label: "WhatsApp" },
            { key: "agreements_total", label: "Agreements", render: (row) => row.activity?.agreements_total || 0 },
            { key: "awaiting_contractor", label: "Awaiting approval", render: (row) => row.activity?.awaiting_contractor || 0 },
            { key: "confirmation_pending", label: "Confirmation pending", render: (row) => row.activity?.confirmation_pending || 0 },
            { key: "queued_notifications", label: "Queue", render: (row) => row.activity?.queued_notifications || 0 },
            { key: "last_agreement_at", label: "Last agreement", render: (row) => row.activity?.last_agreement_at || "-" },
            { key: "last_trace_at", label: "Last trace", render: (row) => row.activity?.last_trace_at || "-" }
          ]}
          rows={rows}
          emptyTitle="No contract worker activity yet."
          emptyDescription="Once businesses start running agreements, their contractor workload will appear here."
        />
      </Panel>
    </>
  );
}

function buildVendorPath(businessId) {
  return businessId ? `/api/admin/vendors?business_id=${encodeURIComponent(businessId)}` : "/api/admin/vendors";
}
