"use client";

import clsx from "clsx";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export function PageHeader({ eyebrow, title, description, action, compact = false }) {
  return (
    <div className={clsx("relative overflow-hidden rounded-[32px] border border-white/70 bg-white/80 shadow-panel backdrop-blur", compact ? "p-5" : "p-6 md:p-8")}>
      <div className="pointer-events-none absolute inset-x-0 top-0 h-28 bg-[linear-gradient(135deg,rgba(183,106,58,0.15),transparent_45%,rgba(29,79,70,0.08))]" />
      <div className="relative flex flex-col gap-5 lg:flex-row lg:items-end lg:justify-between">
        <div className="max-w-3xl">
          {eyebrow ? <div className="text-[11px] uppercase tracking-[0.32em] text-ink/45">{eyebrow}</div> : null}
          <h1 className="mt-3 text-3xl font-semibold tracking-[-0.03em] text-ink md:text-4xl">{title}</h1>
          {description ? <p className="mt-3 text-sm leading-6 text-ink/62 md:text-[15px]">{description}</p> : null}
        </div>
        {action ? <div className="relative z-10 shrink-0">{action}</div> : null}
      </div>
    </div>
  );
}

export function StatCard({ label, value, hint, tone = "default" }) {
  const palette =
    tone === "accent"
      ? "bg-ink text-white border-transparent"
      : tone === "warm"
        ? "bg-[#fff5ea] text-ink border-[#f0dbc4]"
        : "bg-white/85 text-ink border-white/70";
  return (
    <div className={clsx("rounded-[26px] border p-5 shadow-panel", palette)}>
      <div className={clsx("text-[11px] uppercase tracking-[0.28em]", tone === "accent" ? "text-white/65" : "text-ink/48")}>{label}</div>
      <div className="mt-3 text-3xl font-semibold tracking-[-0.03em]">{value}</div>
      {hint ? <div className={clsx("mt-2 text-sm", tone === "accent" ? "text-white/72" : "text-ink/58")}>{hint}</div> : null}
    </div>
  );
}

export function MiniStat({ label, value }) {
  return (
    <div className="rounded-[22px] border border-white/70 bg-sand/55 px-4 py-4">
      <div className="text-[11px] uppercase tracking-[0.24em] text-ink/45">{label}</div>
      <div className="mt-2 text-xl font-semibold text-ink">{value}</div>
    </div>
  );
}

export function Panel({ title, subtitle, action, children, className = "" }) {
  return (
    <section className={clsx("rounded-[30px] border border-white/75 bg-white/82 p-5 shadow-panel md:p-6", className)}>
      {(title || subtitle || action) && (
        <header className="mb-5 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="max-w-3xl">
            {title ? <h2 className="text-lg font-semibold text-ink md:text-xl">{title}</h2> : null}
            {subtitle ? <p className="mt-1 text-sm leading-6 text-ink/58">{subtitle}</p> : null}
          </div>
          {action ? <div className="shrink-0">{action}</div> : null}
        </header>
      )}
      {children}
    </section>
  );
}

export function SectionLabel({ children }) {
  return <div className="mb-2 text-[11px] font-semibold uppercase tracking-[0.24em] text-ink/48">{children}</div>;
}

export function Field({ label, hint, children }) {
  return (
    <label className="block">
      {label ? <div className="mb-2 text-sm font-medium text-ink/72">{label}</div> : null}
      {children}
      {hint ? <div className="mt-2 text-xs text-ink/52">{hint}</div> : null}
    </label>
  );
}

export function ActionButton({ children, tone = "primary", className = "", ...props }) {
  const palette =
    tone === "secondary"
      ? "border border-ink/10 bg-white text-ink hover:border-ink/20"
      : tone === "ghost"
        ? "border border-transparent bg-transparent text-ink/72 hover:bg-white/70"
        : tone === "danger"
          ? "border border-[#f3cabd] bg-[#fff4ef] text-ember hover:bg-[#ffe9de]"
          : "border border-transparent bg-ink text-white hover:bg-[#1c273f]";
  return (
    <button className={clsx("rounded-[18px] px-4 py-3 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-60", palette, className)} {...props}>
      {children}
    </button>
  );
}

export function FilterBar({ children }) {
  return <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">{children}</div>;
}

export function InlineNotice({ tone = "neutral", children }) {
  const palette =
    tone === "error"
      ? "border-[#efc9bb] bg-[#fff3ee] text-[#9e4d2d]"
      : tone === "success"
        ? "border-[#cde4d7] bg-[#eef8f3] text-[#216243]"
        : tone === "warning"
          ? "border-[#ecd6ab] bg-[#fff7e4] text-[#8f6111]"
          : "border-white/80 bg-sand/60 text-ink/70";
  return <div className={clsx("rounded-[22px] border px-4 py-3 text-sm leading-6", palette)}>{children}</div>;
}

export function EmptyState({ title, description, action }) {
  return (
    <div className="grid min-h-52 place-items-center rounded-[26px] border border-dashed border-ink/12 bg-sand/50 px-6 py-8 text-center">
      <div className="max-w-md">
        <div className="text-lg font-semibold text-ink">{title}</div>
        {description ? <p className="mt-2 text-sm leading-6 text-ink/58">{description}</p> : null}
        {action ? <div className="mt-4">{action}</div> : null}
      </div>
    </div>
  );
}

export function LoadingBlock({ label = "Loading..." }) {
  return (
    <div className="grid min-h-40 place-items-center rounded-[26px] border border-white/70 bg-sand/60 px-4 py-8 text-sm text-ink/62">
      {label}
    </div>
  );
}

export function DataTable({ columns, rows, emptyTitle = "No records yet.", emptyDescription = "" }) {
  if (!rows?.length) {
    return <EmptyState title={emptyTitle} description={emptyDescription} />;
  }
  return (
    <div className="overflow-hidden rounded-[24px] border border-ink/8">
      <div className="overflow-x-auto">
        <table className="min-w-full text-left text-sm">
          <thead className="bg-[#f7f2ea] text-ink/54">
            <tr>
              {columns.map((column) => (
                <th key={column.key} className="px-4 py-3 font-medium">
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="bg-white/80">
            {rows.map((row, index) => (
              <tr key={row.id || row.project_id || row.offer_id || row.user_id || index} className="border-t border-ink/6 align-top last:border-b-0">
                {columns.map((column) => (
                  <td key={column.key} className="px-4 py-4 text-ink/82">
                    {column.render ? column.render(row) : row[column.key]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function TrendChart({ data, lines = [{ key: "projects", color: "#b76a3a" }, { key: "matched", color: "#1d4f46" }] }) {
  if (!data?.length) {
    return <EmptyChart label="No trend data yet." />;
  }
  return (
    <div className="h-80">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 12, right: 12, left: -18, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#e2e5df" />
          <XAxis dataKey="date" stroke="#60717f" tick={{ fontSize: 12 }} />
          <YAxis stroke="#60717f" tick={{ fontSize: 12 }} />
          <Tooltip />
          {lines.map((line) => (
            <Line key={line.key} type="monotone" dataKey={line.key} stroke={line.color} strokeWidth={line.width || 3} dot={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function MetricBarChart({ data, xKey = "name", barKey = "count", color = "#29334d" }) {
  if (!data?.length) {
    return <EmptyChart label="No distribution data yet." />;
  }
  return (
    <div className="h-80">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 12, right: 12, left: -18, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#e2e5df" />
          <XAxis dataKey={xKey} stroke="#60717f" tick={{ fontSize: 12 }} />
          <YAxis stroke="#60717f" tick={{ fontSize: 12 }} />
          <Tooltip />
          <Bar dataKey={barKey} fill={color} radius={[10, 10, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function StatusBadge({ value }) {
  const normalized = String(value || "unknown").toLowerCase();
  const label =
    normalized === "pending_contractor"
      ? "awaiting contractor"
      : normalized === "contractor_approved"
        ? "contractor approved"
        : normalized.replaceAll("_", " ");
  const palette =
    normalized === "signed"
      ? "bg-[#dff3e7] text-[#1d6d48]"
      : normalized === "active" || normalized === "clear" || normalized === "contractor_approved"
        ? "bg-[#e7f1ff] text-[#24538c]"
        : normalized === "attention" || normalized === "agreed" || normalized === "confirmation_pending"
          ? "bg-[#fff3dc] text-[#9b5b11]"
          : normalized === "expired" || normalized === "inactive"
            ? "bg-[#f9e2e2] text-[#9c3f3f]"
            : normalized === "pending_contractor" || normalized === "negotiation"
              ? "bg-[#f7ead8] text-[#8a5620]"
              : "bg-sand text-ink/75";
  return <span className={clsx("inline-flex rounded-full px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.16em]", palette)}>{label}</span>;
}

function EmptyChart({ label }) {
  return <div className="grid h-80 place-items-center rounded-[24px] bg-sand/60 text-sm text-ink/62">{label}</div>;
}
