"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { useAuthStore } from "@/lib/auth-store";

export default function LoginPage() {
  const router = useRouter();
  const login = useAuthStore((state) => state.login);
  const [form, setForm] = useState({ email: "", password: "" });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      const session = await login({ email: form.email, password: form.password });
      router.replace(session.user?.role === "superadmin" ? "/overview" : "/inbox");
    } catch (err) {
      setError(err.message || "Login failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-[radial-gradient(circle_at_top,_rgba(29,79,70,0.22),_transparent_24%),linear-gradient(180deg,_#f7efe4,_#e8f2ed)] px-4">
      <div className="grid w-full max-w-5xl gap-6 lg:grid-cols-[1.15fr_0.85fr]">
        <section className="rounded-[32px] border border-white/70 bg-white/30 p-8 text-ink shadow-panel backdrop-blur">
          <div className="text-xs uppercase tracking-[0.28em] text-ink/45">Whappers Console</div>
          <h1 className="mt-4 max-w-xl text-5xl font-semibold leading-tight">Run superadmin oversight, operator inboxes, approvals, and contract execution from one frontend.</h1>
          <p className="mt-5 max-w-2xl text-base text-ink/65">
            Superadmins manage every workspace globally. Business operators manage live client conversations, approvals, and manual WhatsApp takeovers inside the same Next.js application.
          </p>
          <div className="mt-8 grid gap-4 sm:grid-cols-3">
            {[
              "Role-separated auth and workspaces",
              "Live inbox, override, and approvals",
              "Contract review and signature pages"
            ].map((item) => (
              <div key={item} className="rounded-[24px] border border-white/80 bg-white/65 px-5 py-4 text-sm text-ink/78">
                {item}
              </div>
            ))}
          </div>
        </section>
        <section className="rounded-[32px] border border-white/70 bg-white/80 p-8 shadow-panel">
          <div className="mb-6 rounded-[24px] border border-ink/10 bg-sand/55 px-4 py-4 text-sm text-ink/66">
            Use a seeded superadmin login or a business workspace account created through onboarding.
          </div>
          <form className="space-y-4" onSubmit={handleSubmit}>
            <div>
              <label className="mb-2 block text-sm text-ink/60">Email</label>
              <input value={form.email} onChange={(e) => setForm((state) => ({ ...state, email: e.target.value }))} required />
            </div>
            <div>
              <label className="mb-2 block text-sm text-ink/60">Password</label>
              <input type="password" value={form.password} onChange={(e) => setForm((state) => ({ ...state, password: e.target.value }))} required />
            </div>
            {error ? <p className="rounded-2xl bg-[#fff3ef] px-4 py-3 text-sm text-ember">{error}</p> : null}
            <button className="w-full rounded-[20px] bg-ink px-4 py-3 text-sm font-semibold text-white" disabled={loading} type="submit">
              {loading ? "Signing in..." : "Continue"}
            </button>
          </form>
          <div className="mt-5 space-y-2 text-sm text-ink/62">
            <p>
              New business workspace?{" "}
              <Link className="font-semibold text-ember" href="/service-provider-onboarding">
                Start onboarding
              </Link>
            </p>
          </div>
        </section>
      </div>
    </main>
  );
}
