"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ActionButton, Field, InlineNotice, MiniStat, PageHeader, Panel, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

const steps = [
  ["signup", "Workspace created"],
  ["business_profile", "Business profile completed"],
  ["service_scope", "Service scope documented"],
  ["subscription", "Subscription selected"],
  ["activate", "Workspace activated"]
];

const planCards = [
  ["basic", "For early-stage agreement handling and onboarding."],
  ["pro", "Adds more analytics and better workflow visibility."],
  ["enterprise", "Adds deeper operational oversight and logs."]
];

export default function OnboardingPage() {
  const { accessToken, user } = useAuthStore();
  const queryClient = useQueryClient();
  const [profile, setProfile] = useState({
    name: "",
    business_type: "service_contractor",
    contact_phone: "",
    address: "",
    description: "",
    support_details: "",
    policies: ""
  });
  const [selectedPlan, setSelectedPlan] = useState("basic");

  const onboardingQuery = useQuery({
    queryKey: ["onboarding", user?.business_id],
    queryFn: () => apiRequest("/api/onboarding/status", { token: accessToken }),
    enabled: !!accessToken && !!user && user.role !== "superadmin"
  });

  const settingsQuery = useQuery({
    queryKey: ["business-settings", user?.business_id],
    queryFn: () => apiRequest("/api/business/settings", { token: accessToken }),
    enabled: !!accessToken && !!user && user.role !== "superadmin"
  });

  const subscriptionQuery = useQuery({
    queryKey: ["subscription", user?.business_id],
    queryFn: () => apiRequest("/api/subscription/status", { token: accessToken }),
    enabled: !!accessToken && !!user && user.role !== "superadmin"
  });

  useEffect(() => {
    if (settingsQuery.data) {
      setProfile((state) => ({ ...state, ...settingsQuery.data }));
    }
  }, [settingsQuery.data]);

  useEffect(() => {
    if (subscriptionQuery.data?.plan) {
      setSelectedPlan(subscriptionQuery.data.plan);
    }
  }, [subscriptionQuery.data]);

  const stepMutation = useMutation({
    mutationFn: (payload) => apiRequest("/api/onboarding/step", { token: accessToken, method: "POST", body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["onboarding", user?.business_id] })
  });

  const settingsMutation = useMutation({
    mutationFn: (payload) => apiRequest("/api/business/settings", { token: accessToken, method: "PUT", body: payload }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["business-settings", user?.business_id] });
      queryClient.invalidateQueries({ queryKey: ["onboarding", user?.business_id] });
    }
  });

  const subscriptionMutation = useMutation({
    mutationFn: (plan) => apiRequest("/api/subscription/create", { token: accessToken, method: "POST", body: { plan, status: "active" } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["subscription", user?.business_id] });
      stepMutation.mutate({ step: "subscription", mark_complete: false });
    }
  });

  if (user?.role === "superadmin") {
    return <Panel title="Restricted">This onboarding flow is available for tenant workspaces only.</Panel>;
  }

  const onboarding = onboardingQuery.data || {};

  return (
    <>
      <PageHeader
        eyebrow="Onboarding"
        title="Finish workspace activation"
        description="Capture the business profile, select a subscription, and mark the key setup steps that make the agreement engine production-ready."
      />
      <div className="grid gap-4 md:grid-cols-3">
        <MiniStat label="Current step" value={onboarding.step || "signup"} />
        <MiniStat label="Completed steps" value={(onboarding.completed_steps || []).length} />
        <MiniStat label="Subscription" value={subscriptionQuery.data?.plan || "basic"} />
      </div>
      <div className="grid gap-6 xl:grid-cols-[0.78fr_1.22fr]">
        <Panel title="Progress map" subtitle="Mark each step as you complete the workspace setup.">
          <div className="space-y-3">
            {steps.map(([step, label]) => {
              const complete = onboarding.completed_steps?.includes(step) || onboarding.is_complete;
              const current = onboarding.step === step;
              return (
                <button
                  key={step}
                  type="button"
                  onClick={() => stepMutation.mutate({ step, mark_complete: step === "activate" })}
                  className={`flex w-full items-center justify-between rounded-[22px] px-4 py-4 text-left transition ${complete ? "bg-ink text-white" : current ? "bg-[#fff4ea] text-ink" : "bg-sand/55 text-ink"}`}
                >
                  <div>
                    <div className="font-semibold">{label}</div>
                    <div className={`mt-1 text-xs uppercase tracking-[0.22em] ${complete ? "text-white/68" : "text-ink/48"}`}>{step.replaceAll("_", " ")}</div>
                  </div>
                  <StatusBadge value={complete ? "active" : current ? "attention" : "inactive"} />
                </button>
              );
            })}
          </div>
        </Panel>
        <div className="grid gap-6">
          <Panel title="Business profile" subtitle="These details feed the runtime workspace and contract worker-facing messaging.">
            {settingsMutation.error ? <InlineNotice tone="error">{settingsMutation.error.message}</InlineNotice> : null}
            <form
              className="grid gap-4 lg:grid-cols-2"
              onSubmit={(event) => {
                event.preventDefault();
                settingsMutation.mutate(profile);
                stepMutation.mutate({ step: "business_profile", mark_complete: false });
                stepMutation.mutate({ step: "service_scope", mark_complete: false });
              }}
            >
              <Field label="Business name">
                <input value={profile.name || ""} onChange={(e) => setProfile((state) => ({ ...state, name: e.target.value }))} />
              </Field>
              <Field label="Business type">
                <input value={profile.business_type || ""} onChange={(e) => setProfile((state) => ({ ...state, business_type: e.target.value }))} />
              </Field>
              <Field label="Contact phone">
                <input value={profile.contact_phone || ""} onChange={(e) => setProfile((state) => ({ ...state, contact_phone: e.target.value }))} />
              </Field>
              <Field label="Address or service area">
                <input value={profile.address || ""} onChange={(e) => setProfile((state) => ({ ...state, address: e.target.value }))} />
              </Field>
              <div className="lg:col-span-2">
                <Field label="Service scope and specialties">
                  <textarea rows={4} value={profile.description || ""} onChange={(e) => setProfile((state) => ({ ...state, description: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Support and availability">
                  <textarea rows={3} value={profile.support_details || ""} onChange={(e) => setProfile((state) => ({ ...state, support_details: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <Field label="Policies and standard conditions">
                  <textarea rows={3} value={profile.policies || ""} onChange={(e) => setProfile((state) => ({ ...state, policies: e.target.value }))} />
                </Field>
              </div>
              <div className="lg:col-span-2">
                <ActionButton disabled={settingsMutation.isPending} type="submit">
                  {settingsMutation.isPending ? "Saving profile..." : "Save profile"}
                </ActionButton>
              </div>
            </form>
          </Panel>
          <Panel title="Subscription plan" subtitle="Choose the plan that should govern this workspace.">
            {subscriptionMutation.error ? <InlineNotice tone="error">{subscriptionMutation.error.message}</InlineNotice> : null}
            <div className="grid gap-3 md:grid-cols-3">
              {planCards.map(([plan, description]) => (
                <button
                  key={plan}
                  type="button"
                  onClick={() => setSelectedPlan(plan)}
                  className={`rounded-[24px] border px-4 py-5 text-left transition ${selectedPlan === plan ? "border-transparent bg-ink text-white" : "border-ink/10 bg-sand/55 text-ink"}`}
                >
                  <div className="text-base font-semibold capitalize">{plan}</div>
                  <div className={`mt-2 text-sm leading-6 ${selectedPlan === plan ? "text-white/72" : "text-ink/62"}`}>{description}</div>
                </button>
              ))}
            </div>
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
              <InlineNotice>
                Current plan: <strong>{subscriptionQuery.data?.plan || "basic"}</strong>
              </InlineNotice>
              <ActionButton disabled={subscriptionMutation.isPending} onClick={() => subscriptionMutation.mutate(selectedPlan)} type="button">
                {subscriptionMutation.isPending ? "Applying..." : "Apply plan"}
              </ActionButton>
            </div>
          </Panel>
        </div>
      </div>
    </>
  );
}
