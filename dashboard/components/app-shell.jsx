"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useMemo, useState } from "react";

import { ActionButton } from "@/components/ui";
import { useAuthStore } from "@/lib/auth-store";

const navByRole = {
  superadmin: [
    { href: "/reviewer", label: "Review Queue", blurb: "Project QA and contractor handoff" },
    { href: "/overview", label: "Platform Pulse", blurb: "Project and offer health" }
  ],
  business_admin: [
    { href: "/reviewer", label: "Review Queue", blurb: "Project QA and contractor handoff" },
    { href: "/overview", label: "Platform Pulse", blurb: "Project and offer health" }
  ]
};

export default function AppShell({ children }) {
  const pathname = usePathname();
  const router = useRouter();
  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);
  const [mobileOpen, setMobileOpen] = useState(false);

  const nav = useMemo(() => navByRole[user?.role] || navByRole.business_admin, [user?.role]);

  async function handleLogout() {
    await logout();
    router.replace("/login");
  }

  return (
    <div className="min-h-screen bg-[radial-gradient(circle_at_top_left,_rgba(195,97,52,0.16),_transparent_20%),radial-gradient(circle_at_bottom_right,_rgba(35,84,72,0.16),_transparent_24%),linear-gradient(180deg,_#f5ecdf,_#e8efe8)] text-ink">
      <div className="mx-auto max-w-[1600px] px-4 py-4 md:px-6 md:py-6">
        <div className="mb-4 flex items-center justify-between rounded-[28px] border border-white/70 bg-white/70 px-5 py-4 shadow-panel backdrop-blur lg:hidden">
          <div>
            <div className="text-[11px] uppercase tracking-[0.28em] text-ink/44">Vibe Architecture</div>
            <div className="mt-1 text-lg font-semibold">Reviewer Console</div>
          </div>
          <button
            type="button"
            className="rounded-[16px] border border-ink/10 bg-white px-4 py-2 text-sm font-semibold"
            onClick={() => setMobileOpen((state) => !state)}
          >
            {mobileOpen ? "Close" : "Menu"}
          </button>
        </div>
        <div className="grid gap-6 lg:grid-cols-[300px_1fr] xl:grid-cols-[320px_1fr]">
          <aside className={clsx("rounded-[32px] border border-white/70 bg-white/72 p-5 shadow-panel backdrop-blur lg:sticky lg:top-6 lg:block lg:h-[calc(100vh-3rem)] lg:overflow-y-auto", mobileOpen ? "block" : "hidden lg:block")}>
            <div className="overflow-hidden rounded-[26px] bg-[linear-gradient(145deg,#16243a,#263650)] px-5 py-5 text-white">
              <div className="text-[11px] uppercase tracking-[0.32em] text-white/55">Vibe Architecture</div>
              <h1 className="mt-3 text-2xl font-semibold tracking-[-0.03em]">Reviewer Console</h1>
              <p className="mt-2 text-sm leading-6 text-white/72">{user?.email || "Signed-in session"}</p>
              <div className="mt-4 inline-flex rounded-full border border-white/14 bg-white/10 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-white/72">
                {user?.role === "superadmin" ? "Platform reviewer" : "Internal operator"}
              </div>
            </div>
            <nav className="mt-6 space-y-2">
              {nav.map((item) => {
                const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => setMobileOpen(false)}
                    className={clsx(
                      "flex items-start justify-between gap-4 rounded-[22px] px-4 py-4 transition",
                      active ? "bg-ink text-white shadow-[0_18px_45px_-24px_rgba(21,32,43,0.8)]" : "bg-transparent text-ink/82 hover:bg-white"
                    )}
                  >
                    <div>
                      <div className="text-sm font-semibold">{item.label}</div>
                      <div className={clsx("mt-1 text-xs", active ? "text-white/62" : "text-ink/52")}>{item.blurb}</div>
                    </div>
                    <span className={clsx("mt-1 rounded-full px-2 py-1 text-[10px] uppercase tracking-[0.18em]", active ? "bg-white/10 text-white/70" : "bg-sand/70 text-ink/46")}>
                      View
                    </span>
                  </Link>
                );
              })}
            </nav>
            <div className="mt-6 rounded-[24px] border border-ink/8 bg-sand/55 p-4">
              <div className="text-sm font-semibold text-ink">Current mode</div>
              <p className="mt-2 text-sm leading-6 text-ink/58">
                Review design packages, request revisions, issue contractor offers, and monitor how projects move from vibe-based concept work into execution.
              </p>
            </div>
            <div className="mt-6">
              <ActionButton className="w-full" onClick={handleLogout} tone="secondary" type="button">
                Sign out
              </ActionButton>
            </div>
          </aside>
          <main className="min-w-0 space-y-6">{children}</main>
        </div>
      </div>
    </div>
  );
}
