"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ActionButton, DataTable, EmptyState, Field, FilterBar, InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel, StatCard, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

const initialForm = {
  name: "",
  whatsapp_number: "",
  service_provider_phone: "",
  business_type: "service_business",
  description: "",
  business_logic: "",
  sales_persona: "",
  contract_terms_url: "",
  default_offers: [createEmptyOffer()],
  address: "",
  contact_phone: "",
  support_details: "",
  policies: "",
  plan: "basic"
};

export default function BusinessesPage() {
  const { accessToken, user } = useAuthStore();
  const queryClient = useQueryClient();
  const [form, setForm] = useState(initialForm);
  const [selectedBusinessId, setSelectedBusinessId] = useState("");
  const [draft, setDraft] = useState({});
  const [search, setSearch] = useState("");

  const businessesQuery = useQuery({
    queryKey: ["admin-businesses"],
    queryFn: () => apiRequest("/api/admin/businesses", { token: accessToken }),
    enabled: user?.role === "superadmin" && !!accessToken
  });

  const detailQuery = useQuery({
    queryKey: ["admin-business-detail", selectedBusinessId],
    queryFn: () => apiRequest(`/api/admin/businesses/${selectedBusinessId}`, { token: accessToken }),
    enabled: user?.role === "superadmin" && !!accessToken && !!selectedBusinessId
  });

  const createMutation = useMutation({
    mutationFn: (payload) => apiRequest("/api/admin/businesses", { token: accessToken, method: "POST", body: serializeBusinessPayload(payload) }),
    onSuccess: (created) => {
      setForm(initialForm);
      setSelectedBusinessId(created.business_id);
      setDraft({});
      queryClient.invalidateQueries({ queryKey: ["admin-businesses"] });
      queryClient.invalidateQueries({ queryKey: ["admin-business-detail", created.business_id] });
    }
  });

  const updateMutation = useMutation({
    mutationFn: ({ businessId, payload }) =>
      apiRequest(`/api/admin/businesses/${businessId}`, {
        token: accessToken,
        method: "PUT",
        body: serializeBusinessPayload(payload)
      }),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: ["admin-businesses"] });
      queryClient.invalidateQueries({ queryKey: ["admin-business-detail", variables.businessId] });
      setDraft({});
    }
  });

  const subscriptionMutation = useMutation({
    mutationFn: ({ businessId, plan, status }) =>
      apiRequest("/api/subscription/create", {
        token: accessToken,
        method: "POST",
        body: { business_id: businessId, plan, status }
      }),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: ["admin-businesses"] });
      queryClient.invalidateQueries({ queryKey: ["admin-business-detail", variables.businessId] });
    }
  });

  const deleteMutation = useMutation({
    mutationFn: (businessId) => apiRequest(`/api/admin/businesses/${businessId}`, { token: accessToken, method: "DELETE" }),
    onSuccess: (_, businessId) => {
      if (selectedBusinessId === businessId) {
        setSelectedBusinessId("");
        setDraft({});
      }
      queryClient.invalidateQueries({ queryKey: ["admin-businesses"] });
    }
  });

  const rows = useMemo(() => {
    const list = businessesQuery.data || [];
    const needle = search.trim().toLowerCase();
    if (!needle) {
      return list;
    }
    return list.filter((row) =>
      [row.name, row.business_id, row.service_provider_phone || row.vendor_phone, row.whatsapp_number, row.business_type]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(needle))
    );
  }, [businessesQuery.data, search]);

  const selectedBusiness = detailQuery.data || (businessesQuery.data || []).find((row) => row.business_id === selectedBusinessId) || null;
  const activeEditor = Object.keys(draft).length ? draft : sanitizeBusinessPayload(selectedBusiness);
  const businessStats = summarizeRows(businessesQuery.data || []);

  if (user?.role !== "superadmin") {
    return <Panel title="Restricted">This view is available to superadmins only.</Panel>;
  }

  return (
    <>
      <PageHeader
        eyebrow="Businesses"
        title="Tenant directory and workspace provisioning"
        description="Create new service businesses, adjust subscription and workflow controls, and inspect each tenant in a proper detail workspace."
        action={
          <ActionButton tone="secondary" type="button" onClick={() => businessesQuery.refetch()}>
            Refresh list
          </ActionButton>
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Businesses" value={businessStats.total} hint={`${businessStats.active} active`} tone="accent" />
        <StatCard label="Signed agreements" value={businessStats.signed} hint="Across all tenants" />
        <StatCard label="Pending provider" value={businessStats.pendingProvider} hint="Need response or reminder" tone="warm" />
        <StatCard label="Inactive" value={businessStats.inactive} hint="Disabled or paused workspaces" />
      </div>
      <Panel title="Create a new business" subtitle="Provision a tenant and seed its initial workflow, messaging, and subscription configuration.">
        {createMutation.error ? <InlineNotice tone="error">{createMutation.error.message}</InlineNotice> : null}
        <form
          className="grid gap-4 lg:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault();
            createMutation.mutate(form);
          }}
        >
          <Field label="Business name">
            <input required placeholder="Aarav Interiors" value={form.name} onChange={(e) => setForm((state) => ({ ...state, name: e.target.value }))} />
          </Field>
          <Field label="Business type">
            <select value={form.business_type} onChange={(e) => setForm((state) => ({ ...state, business_type: e.target.value }))}>
              <option value="service_provider">Service provider</option>
              <option value="service_business">Service business</option>
              <option value="field_services">Field services</option>
              <option value="agency">Agency</option>
              <option value="general_service_business">General services</option>
            </select>
          </Field>
          <Field label="WhatsApp number">
            <input required placeholder="+919999999999" value={form.whatsapp_number} onChange={(e) => setForm((state) => ({ ...state, whatsapp_number: e.target.value }))} />
          </Field>
          <Field label="Service provider phone">
            <input required placeholder="+919999999999" value={form.service_provider_phone} onChange={(e) => setForm((state) => ({ ...state, service_provider_phone: e.target.value }))} />
          </Field>
          <Field label="Contact phone">
            <input placeholder="+919999999999" value={form.contact_phone} onChange={(e) => setForm((state) => ({ ...state, contact_phone: e.target.value }))} />
          </Field>
          <Field label="Plan">
            <select value={form.plan} onChange={(e) => setForm((state) => ({ ...state, plan: e.target.value }))}>
              <option value="basic">Basic</option>
              <option value="pro">Pro</option>
              <option value="enterprise">Enterprise</option>
            </select>
          </Field>
          <div className="lg:col-span-2">
            <Field label="Service profile">
              <textarea rows={4} placeholder="Describe the business, operating model, or typical contract scope." value={form.description} onChange={(e) => setForm((state) => ({ ...state, description: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <Field label="Business logic">
              <textarea rows={4} placeholder="Explain how this business works, how pricing is decided, what upsells matter, when the provider must approve exceptions, and what makes a lead qualified." value={form.business_logic} onChange={(e) => setForm((state) => ({ ...state, business_logic: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <Field label="Sales persona">
              <textarea rows={3} placeholder="Describe the tone and selling style the agent should use, such as consultative, premium, fast-closing, detail-oriented, or comparison-led." value={form.sales_persona} onChange={(e) => setForm((state) => ({ ...state, sales_persona: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <Field label="Contract terms URL">
              <input placeholder="https://example.com/contract-terms" value={form.contract_terms_url} onChange={(e) => setForm((state) => ({ ...state, contract_terms_url: e.target.value }))} />
            </Field>
          </div>
          <Field label="Address or service area">
            <input placeholder="Bangalore, Karnataka" value={form.address} onChange={(e) => setForm((state) => ({ ...state, address: e.target.value }))} />
          </Field>
          <Field label="Support notes">
            <input placeholder="Available Mon-Sat, 9am-7pm" value={form.support_details} onChange={(e) => setForm((state) => ({ ...state, support_details: e.target.value }))} />
          </Field>
          <div className="lg:col-span-2">
            <Field label="Standard conditions or policies">
              <textarea rows={3} placeholder="Advance payment rules, revision policy, material exclusions, and similar notes." value={form.policies} onChange={(e) => setForm((state) => ({ ...state, policies: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <DefaultOffersEditor offers={form.default_offers} onChange={(offers) => setForm((state) => ({ ...state, default_offers: offers }))} />
          </div>
          <div className="lg:col-span-2">
            <ActionButton disabled={createMutation.isPending} type="submit">
              {createMutation.isPending ? "Creating business..." : "Create business"}
            </ActionButton>
          </div>
        </form>
      </Panel>
      <Panel title="Business directory" subtitle="Search, select, and inspect active tenants. Selecting a row opens the full detail workspace below.">
        <FilterBar>
          <Field label="Search">
            <input placeholder="Search by name, phone, business ID, or type" value={search} onChange={(e) => setSearch(e.target.value)} />
          </Field>
        </FilterBar>
        {businessesQuery.isLoading ? <LoadingBlock label="Loading tenant directory..." /> : null}
        {businessesQuery.error ? <InlineNotice tone="error">{businessesQuery.error.message}</InlineNotice> : null}
        <DataTable
          columns={[
            { key: "name", label: "Business" },
            { key: "business_type", label: "Type" },
            { key: "whatsapp_number", label: "WhatsApp" },
            { key: "plan", label: "Plan", render: (row) => row.subscription?.plan || "basic" },
            { key: "state", label: "State", render: (row) => <StatusBadge value={row.active ? "active" : "inactive"} /> },
            { key: "agreements", label: "Agreements", render: (row) => row.summary?.agreement_count || 0 },
            { key: "signed", label: "Signed", render: (row) => row.summary?.signed_agreements || 0 },
            {
              key: "actions",
              label: "Actions",
              render: (row) => (
                <div className="flex flex-wrap gap-2">
                  <ActionButton
                    tone={selectedBusinessId === row.business_id ? "primary" : "secondary"}
                    type="button"
                    className="px-3 py-2 text-xs"
                    onClick={() => {
                      setSelectedBusinessId(row.business_id);
                      setDraft({});
                    }}
                  >
                    {selectedBusinessId === row.business_id ? "Selected" : "Open"}
                  </ActionButton>
                  <ActionButton tone="danger" type="button" className="px-3 py-2 text-xs" onClick={() => deleteMutation.mutate(row.business_id)}>
                    {deleteMutation.isPending && deleteMutation.variables === row.business_id ? "Disabling..." : "Disable"}
                  </ActionButton>
                </div>
              )
            }
          ]}
          rows={rows}
          emptyTitle="No businesses found."
          emptyDescription="Adjust your search or create the first business from the form above."
        />
      </Panel>
      <Panel
        title={selectedBusiness ? `${selectedBusiness.name} workspace detail` : "Business detail workspace"}
        subtitle={
          selectedBusiness
            ? "Use the full-width editor to update tenant metadata, workflow controls, subscription state, and quickly inspect recent agreement activity."
            : "Select a business from the directory to open its full detail view."
        }
      >
        {!selectedBusinessId ? (
          <EmptyState title="No business selected." description="Choose a business from the directory above to manage its settings and inspect recent activity." />
        ) : detailQuery.isLoading ? (
          <LoadingBlock label="Loading business detail..." />
        ) : detailQuery.error ? (
          <InlineNotice tone="error">{detailQuery.error.message}</InlineNotice>
        ) : selectedBusiness ? (
          <div className="grid gap-6">
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
              <MiniStat label="Business ID" value={selectedBusiness.business_id} />
              <MiniStat label="Onboarding step" value={selectedBusiness.onboarding?.step || "signup"} />
              <MiniStat label="Active agreements" value={selectedBusiness.summary?.active_agreements || 0} />
              <MiniStat label="Signed agreements" value={selectedBusiness.summary?.signed_agreements || 0} />
            </div>
            {updateMutation.error ? <InlineNotice tone="error">{updateMutation.error.message}</InlineNotice> : null}
            {subscriptionMutation.error ? <InlineNotice tone="error">{subscriptionMutation.error.message}</InlineNotice> : null}
            <form
              className="grid gap-4 lg:grid-cols-2"
              onSubmit={(event) => {
                event.preventDefault();
                updateMutation.mutate({ businessId: selectedBusiness.business_id, payload: activeEditor });
              }}
            >
              <Field label="Business name">
                <input value={activeEditor.name || ""} onChange={(e) => setDraft((state) => ({ ...state, name: e.target.value }))} />
              </Field>
              <Field label="Business type">
                <input value={activeEditor.business_type || ""} onChange={(e) => setDraft((state) => ({ ...state, business_type: e.target.value }))} />
              </Field>
              <Field label="WhatsApp number">
                <input value={activeEditor.whatsapp_number || ""} onChange={(e) => setDraft((state) => ({ ...state, whatsapp_number: e.target.value }))} />
              </Field>
              <Field label="Service provider phone">
                <input value={activeEditor.service_provider_phone || activeEditor.vendor_phone || ""} onChange={(e) => setDraft((state) => ({ ...state, service_provider_phone: e.target.value }))} />
              </Field>
              <Field label="Contact phone">
                <input value={activeEditor.contact_phone || ""} onChange={(e) => setDraft((state) => ({ ...state, contact_phone: e.target.value }))} />
              </Field>
              <Field label="Address">
                <input value={activeEditor.address || ""} onChange={(e) => setDraft((state) => ({ ...state, address: e.target.value }))} />
              </Field>
              <div className="lg:col-span-2">
                <Field label="Description">
                  <textarea rows={4} value={activeEditor.description || ""} onChange={(e) => setDraft((state) => ({ ...state, description: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Business logic">
                  <textarea rows={4} value={activeEditor.business_logic || ""} onChange={(e) => setDraft((state) => ({ ...state, business_logic: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Sales persona">
                  <textarea rows={3} value={activeEditor.sales_persona || ""} onChange={(e) => setDraft((state) => ({ ...state, sales_persona: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Contract terms URL">
                  <input value={activeEditor.contract_terms_url || ""} onChange={(e) => setDraft((state) => ({ ...state, contract_terms_url: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Support details">
                  <textarea rows={3} value={activeEditor.support_details || ""} onChange={(e) => setDraft((state) => ({ ...state, support_details: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Policies">
                  <textarea rows={3} value={activeEditor.policies || ""} onChange={(e) => setDraft((state) => ({ ...state, policies: e.target.value }))} />
                </Field>
              </div>
              <Field label="Messages per minute">
                <input
                  type="number"
                  value={activeEditor.messaging_rate_limit_per_minute ?? ""}
                  onChange={(e) => setDraft((state) => ({ ...state, messaging_rate_limit_per_minute: e.target.value ? Number(e.target.value) : null }))}
                />
              </Field>
              <Field label="Automation cooldown (minutes)">
                <input
                  type="number"
                  value={activeEditor.automation_cooldown_minutes ?? ""}
                  onChange={(e) => setDraft((state) => ({ ...state, automation_cooldown_minutes: e.target.value ? Number(e.target.value) : null }))}
                />
              </Field>
              <Field label="Automation messages per day">
                <input
                  type="number"
                  value={activeEditor.automation_max_messages_per_day ?? ""}
                  onChange={(e) => setDraft((state) => ({ ...state, automation_max_messages_per_day: e.target.value ? Number(e.target.value) : null }))}
                />
              </Field>
              <Field label="Workspace status">
                <select value={String(activeEditor.active ?? selectedBusiness.active ?? true)} onChange={(e) => setDraft((state) => ({ ...state, active: e.target.value === "true" }))}>
                  <option value="true">Active</option>
                  <option value="false">Inactive</option>
                </select>
              </Field>
              <div className="lg:col-span-2">
                <DefaultOffersEditor
                  offers={activeEditor.default_offers || []}
                  onChange={(offers) => setDraft((state) => ({ ...state, default_offers: offers }))}
                />
              </div>
              <div className="lg:col-span-2 flex flex-wrap gap-3">
                <ActionButton disabled={updateMutation.isPending} type="submit">
                  {updateMutation.isPending ? "Saving changes..." : "Save business"}
                </ActionButton>
                <ActionButton
                  tone="secondary"
                  type="button"
                  onClick={() => setDraft(sanitizeBusinessPayload(selectedBusiness))}
                >
                  Reset form
                </ActionButton>
              </div>
            </form>
            <div className="grid gap-6 xl:grid-cols-[0.9fr_1.1fr]">
              <Panel title="Subscription and onboarding" className="border border-ink/6 bg-sand/35 shadow-none">
                <div className="grid gap-4">
                  <Field label="Plan">
                    <select
                      value={activeEditor.subscription?.plan || selectedBusiness.subscription?.plan || "basic"}
                      onChange={(e) =>
                        setDraft((state) => ({
                          ...state,
                          subscription: {
                            ...(selectedBusiness.subscription || {}),
                            ...(state.subscription || {}),
                            plan: e.target.value
                          }
                        }))
                      }
                    >
                      <option value="basic">Basic</option>
                      <option value="pro">Pro</option>
                      <option value="enterprise">Enterprise</option>
                    </select>
                  </Field>
                  <Field label="Subscription status">
                    <select
                      value={activeEditor.subscription?.status || selectedBusiness.subscription?.status || "active"}
                      onChange={(e) =>
                        setDraft((state) => ({
                          ...state,
                          subscription: {
                            ...(selectedBusiness.subscription || {}),
                            ...(state.subscription || {}),
                            status: e.target.value
                          }
                        }))
                      }
                    >
                      <option value="trialing">Trialing</option>
                      <option value="active">Active</option>
                      <option value="inactive">Inactive</option>
                    </select>
                  </Field>
                  <ActionButton
                    type="button"
                    onClick={() =>
                      subscriptionMutation.mutate({
                        businessId: selectedBusiness.business_id,
                        plan: activeEditor.subscription?.plan || selectedBusiness.subscription?.plan || "basic",
                        status: activeEditor.subscription?.status || selectedBusiness.subscription?.status || "active"
                      })
                    }
                  >
                    {subscriptionMutation.isPending ? "Saving subscription..." : "Save subscription"}
                  </ActionButton>
                  <InlineNotice>
                    Current onboarding step: <strong>{selectedBusiness.onboarding?.step || "signup"}</strong>
                  </InlineNotice>
                </div>
              </Panel>
              <Panel title="Recent agreements" className="border border-ink/6 bg-sand/35 shadow-none">
                <DataTable
                  columns={[
                    { key: "agreement_id", label: "Agreement" },
                    { key: "client_phone", label: "Client" },
                    { key: "state", label: "State", render: (row) => <StatusBadge value={row.state} /> },
                    { key: "updated_at", label: "Updated" }
                  ]}
                  rows={selectedBusiness.recent_agreements || []}
                  emptyTitle="No recent agreements."
                  emptyDescription="This business has not created any agreement workflow instances yet."
                />
              </Panel>
            </div>
          </div>
        ) : null}
      </Panel>
    </>
  );
}

function sanitizeBusinessPayload(payload) {
  if (!payload) {
    return {};
  }
  return {
    name: payload.name || "",
    slug: payload.slug || "",
    whatsapp_number: payload.whatsapp_number || "",
    service_provider_phone: payload.service_provider_phone || payload.vendor_phone || "",
    vendor_phone: payload.vendor_phone || payload.service_provider_phone || "",
    business_type: payload.business_type || "service_business",
    description: payload.description || "",
    business_logic: payload.business_logic || "",
    sales_persona: payload.sales_persona || "",
    contract_terms_url: payload.contract_terms_url || "",
    default_offers: sanitizeOffers(payload.default_offers || []),
    address: payload.address || "",
    hours: payload.hours || "",
    contact_phone: payload.contact_phone || "",
    support_details: payload.support_details || "",
    policies: payload.policies || "",
    delivery_info: payload.delivery_info || "",
    active: payload.active,
    messaging_rate_limit_per_minute: payload.messaging_rate_limit_per_minute ?? null,
    automation_cooldown_minutes: payload.automation_cooldown_minutes ?? null,
    automation_max_messages_per_day: payload.automation_max_messages_per_day ?? null
  };
}

function serializeBusinessPayload(payload) {
  const normalized = sanitizeBusinessPayload(payload);
  return {
    ...normalized,
    default_offers: serializeOffers(normalized.default_offers)
  };
}

function createEmptyOffer() {
  return {
    offer_id: "",
    title: "",
    summary: "",
    scope_of_work: "",
    price: "",
    timeline: "",
    conditions: ""
  };
}

function sanitizeOffers(offers) {
  return (offers || [])
    .map((offer) => ({
      offer_id: offer.offer_id || "",
      title: offer.title || "",
      summary: offer.summary || "",
      scope_of_work: offer.scope_of_work || "",
      price: offer.price ?? "",
      timeline: offer.timeline || "",
      conditions: Array.isArray(offer.conditions) ? offer.conditions.join("\n") : offer.conditions || "",
      active: offer.active ?? true
    }))
    .filter((offer) => offer.title || offer.scope_of_work || offer.summary);
}

function serializeOffers(offers) {
  return (offers || [])
    .map((offer) => ({
      offer_id: offer.offer_id || undefined,
      title: offer.title?.trim() || "",
      summary: offer.summary?.trim() || "",
      scope_of_work: offer.scope_of_work?.trim() || "",
      price: Number(offer.price || 0),
      timeline: offer.timeline?.trim() || "",
      conditions: String(offer.conditions || "")
        .split("\n")
        .map((item) => item.trim())
        .filter(Boolean),
      active: offer.active !== false
    }))
    .filter((offer) => offer.title || offer.scope_of_work);
}

function DefaultOffersEditor({ offers, onChange }) {
  const rows = offers?.length ? offers : [createEmptyOffer()];

  return (
    <Panel title="Default offers" subtitle="These are the starting offers the agent can use before checking with the service provider.">
      <div className="grid gap-4">
        {rows.map((offer, index) => (
          <div key={offer.offer_id || `offer-${index}`} className="grid gap-4 rounded-[28px] border border-white/75 bg-sand/55 p-4 lg:grid-cols-2">
            <Field label="Offer title">
              <input value={offer.title || ""} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, title: e.target.value } : row)))} />
            </Field>
            <Field label="Price">
              <input type="number" value={offer.price ?? ""} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, price: e.target.value } : row)))} />
            </Field>
            <div className="lg:col-span-2">
              <Field label="Summary">
                <textarea rows={2} value={offer.summary || ""} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, summary: e.target.value } : row)))} />
              </Field>
            </div>
            <div className="lg:col-span-2">
              <Field label="Scope of work">
                <textarea rows={3} value={offer.scope_of_work || ""} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, scope_of_work: e.target.value } : row)))} />
              </Field>
            </div>
            <Field label="Timeline">
              <input value={offer.timeline || ""} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, timeline: e.target.value } : row)))} />
            </Field>
            <Field label="Offer status">
              <select value={String(offer.active !== false)} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, active: e.target.value === "true" } : row)))}>
                <option value="true">Active</option>
                <option value="false">Inactive</option>
              </select>
            </Field>
            <div className="lg:col-span-2">
              <Field label="Conditions">
                <textarea rows={3} placeholder="One condition per line" value={offer.conditions || ""} onChange={(e) => onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, conditions: e.target.value } : row)))} />
              </Field>
            </div>
            <div className="lg:col-span-2 flex flex-wrap gap-3">
              <ActionButton tone="secondary" type="button" onClick={() => onChange([...rows, createEmptyOffer()])}>
                Add offer
              </ActionButton>
              <ActionButton tone="danger" type="button" onClick={() => onChange(rows.length > 1 ? rows.filter((_, rowIndex) => rowIndex !== index) : [createEmptyOffer()])}>
                Remove offer
              </ActionButton>
            </div>
          </div>
        ))}
      </div>
    </Panel>
  );
}

function summarizeRows(rows) {
  return rows.reduce(
    (accumulator, row) => {
      accumulator.total += 1;
      if (row.active) {
        accumulator.active += 1;
      } else {
        accumulator.inactive += 1;
      }
      accumulator.signed += row.summary?.signed_agreements || 0;
      accumulator.pendingProvider += row.summary?.workflow_health?.state_breakdown?.pending_contractor || 0;
      return accumulator;
    },
    { total: 0, active: 0, inactive: 0, signed: 0, pendingProvider: 0 }
  );
}
