"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { signupRequest } from "@/lib/api";
import { useAuthStore } from "@/lib/auth-store";

const plans = [
  {
    key: "basic",
    title: "Basic",
    price: "Free to start",
    description: "Run service-provider discovery, agreement drafting, and onboarding from one workspace."
  },
  {
    key: "pro",
    title: "Pro",
    price: "Growth ready",
    description: "Adds workflow analytics, negotiation visibility, and better operational reporting."
  },
  {
    key: "enterprise",
    title: "Enterprise",
    price: "Multi-team",
    description: "Adds service-provider oversight, activity inspection, and higher-touch operational controls."
  }
];

export default function ContractorOnboardingPage() {
  const router = useRouter();
  const setSession = useAuthStore((state) => state.setSession);
  const [form, setForm] = useState({
    owner_name: "",
    email: "",
    password: "",
    business_name: "",
    business_type: "service_business",
    phone: "",
    whatsapp_number: "",
    address: "",
    description: "",
    support_details: "",
    policies: "",
    plan: "pro"
  });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      const session = await signupRequest(form);
      setSession(session);
      router.replace("/onboarding");
    } catch (err) {
      setError(err.message || "Service provider onboarding failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="min-h-screen bg-[radial-gradient(circle_at_top_left,_rgba(29,79,70,0.2),_transparent_24%),linear-gradient(180deg,_#edf4ef,_#f7efe4)] px-4 py-10 text-ink">
      <div className="mx-auto grid max-w-6xl gap-6 lg:grid-cols-[1.1fr_0.9fr]">
        <section className="rounded-[32px] border border-white/70 bg-white/75 p-8 shadow-panel backdrop-blur">
          <div className="text-xs uppercase tracking-[0.28em] text-ink/45">Service Provider Onboarding</div>
          <h1 className="mt-4 text-5xl font-semibold leading-tight">Launch a service provider workspace that is ready for negotiation, approval, and signing.</h1>
          <p className="mt-4 max-w-2xl text-base text-ink/65">
            Capture your operating profile, pick a plan, and create the tenant that will run your WhatsApp agreement workflow.
          </p>
          <div className="mt-8 grid gap-4">
            {plans.map((plan) => (
              <button
                key={plan.key}
                type="button"
                onClick={() => setForm((state) => ({ ...state, plan: plan.key }))}
                className={`rounded-[28px] border px-5 py-5 text-left transition ${form.plan === plan.key ? "border-ink bg-ink text-white" : "border-white/80 bg-white/70 text-ink"}`}
              >
                <div className="flex items-center justify-between gap-4">
                  <div>
                    <div className="text-lg font-semibold">{plan.title}</div>
                    <div className="mt-1 text-sm opacity-80">{plan.description}</div>
                  </div>
                  <div className="rounded-full border border-current/15 px-4 py-2 text-xs uppercase tracking-[0.24em]">{plan.price}</div>
                </div>
              </button>
            ))}
          </div>
        </section>
        <section className="rounded-[32px] border border-white/70 bg-white/85 p-8 shadow-panel">
          <h2 className="text-2xl font-semibold">Workspace details</h2>
          <form className="mt-6 grid gap-4" onSubmit={handleSubmit}>
            <input placeholder="Owner name" value={form.owner_name} onChange={(e) => setForm((state) => ({ ...state, owner_name: e.target.value }))} required />
            <input placeholder="Email" value={form.email} onChange={(e) => setForm((state) => ({ ...state, email: e.target.value }))} required />
            <input type="password" placeholder="Password" value={form.password} onChange={(e) => setForm((state) => ({ ...state, password: e.target.value }))} required />
            <input placeholder="Service provider or business name" value={form.business_name} onChange={(e) => setForm((state) => ({ ...state, business_name: e.target.value }))} required />
            <div className="grid gap-4 md:grid-cols-2">
              <input placeholder="Primary phone" value={form.phone} onChange={(e) => setForm((state) => ({ ...state, phone: e.target.value }))} required />
              <input placeholder="WhatsApp number" value={form.whatsapp_number} onChange={(e) => setForm((state) => ({ ...state, whatsapp_number: e.target.value }))} />
            </div>
            <input placeholder="Service area or address" value={form.address} onChange={(e) => setForm((state) => ({ ...state, address: e.target.value }))} />
            <textarea rows={4} placeholder="Services, specialties, or scope you usually handle" value={form.description} onChange={(e) => setForm((state) => ({ ...state, description: e.target.value }))} />
            <textarea rows={3} placeholder="Availability, support notes, or response expectations" value={form.support_details} onChange={(e) => setForm((state) => ({ ...state, support_details: e.target.value }))} />
            <textarea rows={3} placeholder="Any standard conditions or policy notes" value={form.policies} onChange={(e) => setForm((state) => ({ ...state, policies: e.target.value }))} />
            {error ? <p className="rounded-2xl bg-[#fff3ef] px-4 py-3 text-sm text-ember">{error}</p> : null}
            <button className="rounded-[20px] bg-ink px-5 py-3 text-sm font-semibold text-white" disabled={loading} type="submit">
              {loading ? "Creating workspace..." : "Create service provider workspace"}
            </button>
            <Link href="/login" className="text-sm font-medium text-ink/65">
              Back to login
            </Link>
          </form>
        </section>
      </div>
    </main>
  );
}
