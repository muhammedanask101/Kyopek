"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ActionButton, Field, InlineNotice, LoadingBlock, MiniStat, PageHeader, Panel, StatCard } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

export default function SettingsPage() {
  const { accessToken, user } = useAuthStore();
  const queryClient = useQueryClient();
  const isSuperadmin = user?.role === "superadmin";
  const [form, setForm] = useState({});

  const adminOverviewQuery = useQuery({
    queryKey: ["settings-admin-overview"],
    queryFn: () => apiRequest("/api/admin/overview", { token: accessToken }),
    enabled: !!accessToken && !!user && isSuperadmin
  });

  const adminUsageQuery = useQuery({
    queryKey: ["settings-admin-usage"],
    queryFn: () => apiRequest("/api/admin/usage", { token: accessToken }),
    enabled: !!accessToken && !!user && isSuperadmin
  });

  const settingsQuery = useQuery({
    queryKey: ["settings", user?.business_id],
    queryFn: () => apiRequest("/api/business/settings", { token: accessToken }),
    enabled: !!accessToken && !!user && !isSuperadmin
  });

  useEffect(() => {
    if (!settingsQuery.data) return;
    setForm(settingsQuery.data);
  }, [settingsQuery.data]);

  const mutation = useMutation({
    mutationFn: (payload) => apiRequest("/api/business/settings", { token: accessToken, method: "PUT", body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings", user?.business_id] })
  });

  if (isSuperadmin) {
    const overview = adminOverviewQuery.data || {};
    const usage = adminUsageQuery.data || {};
    return (
      <>
        <PageHeader
          eyebrow="Settings"
          title="Platform administration and auth"
          description="This page centralizes operational platform status plus the local command used to seed or rotate the superadmin account."
        />
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <StatCard label="Active businesses" value={overview.active_businesses || 0} tone="accent" />
          <StatCard label="Agreements" value={overview.agreements || 0} />
          <StatCard label="Messages" value={usage.messages || 0} tone="warm" />
          <StatCard label="Tracked customers" value={usage.customers || 0} />
        </div>
        {(adminOverviewQuery.isLoading || adminUsageQuery.isLoading) ? <LoadingBlock label="Loading platform settings..." /> : null}
        {adminOverviewQuery.error ? <InlineNotice tone="error">{adminOverviewQuery.error.message}</InlineNotice> : null}
        {adminUsageQuery.error ? <InlineNotice tone="error">{adminUsageQuery.error.message}</InlineNotice> : null}
        <div className="grid gap-6 xl:grid-cols-[0.95fr_1.05fr]">
          <Panel title="Superadmin access" subtitle="Credential seeding is handled locally through the backend seed script.">
            <div className="space-y-4 text-sm leading-6 text-ink/68">
              <InlineNotice tone="success">
                Current session: <strong>{user?.email}</strong>
              </InlineNotice>
              <p>Seed or rotate the superadmin user locally with the command below.</p>
              <pre className="overflow-auto rounded-[24px] bg-[#1d273c] px-4 py-4 text-xs text-white/88">{`python scripts/seed_superadmin.py --email admin@example.com --password "change-me"`}</pre>
              <p>The frontend uses normal email and password authentication against `/api/auth/login`; no separate admin token flow is required.</p>
            </div>
          </Panel>
          <Panel title="Operational footprint" subtitle="High-level platform counters surfaced from the live usage endpoints.">
            <div className="grid gap-3 md:grid-cols-2">
              <MiniStat label="Customers tracked" value={usage.customers || 0} />
              <MiniStat label="Service providers tracked" value={usage.service_providers || 0} />
              <MiniStat label="Signed agreements" value={overview.signed_agreements || 0} />
              <MiniStat label="Recent activity" value={overview.recent_activity_count || 0} />
            </div>
          </Panel>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader
        eyebrow="Settings"
        title="Business profile and workflow controls"
        description="Update the operational profile consumed by the agreement engine, WhatsApp messages, and automation guardrails."
      />
      {settingsQuery.isLoading ? <LoadingBlock label="Loading business settings..." /> : null}
      {settingsQuery.error ? <InlineNotice tone="error">{settingsQuery.error.message}</InlineNotice> : null}
      {mutation.error ? <InlineNotice tone="error">{mutation.error.message}</InlineNotice> : null}
      <Panel title="Editable business settings" subtitle="Changes here immediately affect the active workspace configuration used by the backend APIs.">
        <form
          className="grid gap-4 lg:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault();
            mutation.mutate(form);
          }}
        >
          <Field label="Business name">
            <input value={form.name || ""} onChange={(e) => setForm((state) => ({ ...state, name: e.target.value }))} />
          </Field>
          <Field label="Business type">
            <input value={form.business_type || ""} onChange={(e) => setForm((state) => ({ ...state, business_type: e.target.value }))} />
          </Field>
          <Field label="Contact phone">
            <input value={form.contact_phone || ""} onChange={(e) => setForm((state) => ({ ...state, contact_phone: e.target.value }))} />
          </Field>
          <Field label="Service provider phone">
            <input value={form.service_provider_phone || form.vendor_phone || ""} onChange={(e) => setForm((state) => ({ ...state, service_provider_phone: e.target.value }))} />
          </Field>
          <Field label="Address">
            <input value={form.address || ""} onChange={(e) => setForm((state) => ({ ...state, address: e.target.value }))} />
          </Field>
          <Field label="Hours">
            <input value={form.hours || ""} onChange={(e) => setForm((state) => ({ ...state, hours: e.target.value }))} />
          </Field>
          <Field label="Sales persona">
            <input value={form.sales_persona || ""} onChange={(e) => setForm((state) => ({ ...state, sales_persona: e.target.value }))} />
          </Field>
          <div className="lg:col-span-2">
            <Field label="Description">
              <textarea rows={4} value={form.description || ""} onChange={(e) => setForm((state) => ({ ...state, description: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <Field label="Business logic">
              <textarea rows={4} value={form.business_logic || ""} onChange={(e) => setForm((state) => ({ ...state, business_logic: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <Field label="Policies">
              <textarea rows={4} value={form.policies || ""} onChange={(e) => setForm((state) => ({ ...state, policies: e.target.value }))} />
            </Field>
          </div>
          <div className="lg:col-span-2">
            <Field label="Contract terms URL">
              <input value={form.contract_terms_url || ""} onChange={(e) => setForm((state) => ({ ...state, contract_terms_url: e.target.value }))} />
            </Field>
          </div>
          <Field label="Messages per minute">
            <input
              type="number"
              value={form.messaging_rate_limit_per_minute ?? ""}
              onChange={(e) => setForm((state) => ({ ...state, messaging_rate_limit_per_minute: e.target.value ? Number(e.target.value) : null }))}
            />
          </Field>
          <Field label="Automation cooldown (minutes)">
            <input
              type="number"
              value={form.automation_cooldown_minutes ?? ""}
              onChange={(e) => setForm((state) => ({ ...state, automation_cooldown_minutes: e.target.value ? Number(e.target.value) : null }))}
            />
          </Field>
          <Field label="Automation messages per day">
            <input
              type="number"
              value={form.automation_max_messages_per_day ?? ""}
              onChange={(e) => setForm((state) => ({ ...state, automation_max_messages_per_day: e.target.value ? Number(e.target.value) : null }))}
            />
          </Field>
          <div className="lg:col-span-2">
            <ActionButton disabled={mutation.isPending} type="submit">
              {mutation.isPending ? "Saving settings..." : "Save settings"}
            </ActionButton>
          </div>
        </form>
      </Panel>
    </>
  );
}
