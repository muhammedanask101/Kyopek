"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";

import SignaturePad from "@/components/signature-pad";
import { ActionButton, InlineNotice, LoadingBlock, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";

export default function ChangeOrderPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const changeOrderId = String(params?.changeOrderId || "");
  const token = String(searchParams.get("token") || "");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [signerName, setSignerName] = useState("");
  const [signature, setSignature] = useState("");
  const [signing, setSigning] = useState(false);
  const [result, setResult] = useState(null);

  const load = useCallback(async () => {
    if (!changeOrderId || !token) {
      setError("Change-order token is missing.");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const payload = await apiRequest(`/api/contracts/change-orders/${changeOrderId}?token=${encodeURIComponent(token)}`);
      setData(payload);
    } catch (err) {
      setError(err.message || "Failed to load the change order.");
    } finally {
      setLoading(false);
    }
  }, [changeOrderId, token]);

  useEffect(() => {
    load();
  }, [load]);

  const fields = useMemo(() => {
    const current = data?.current_terms || {};
    const approved = data?.approved_terms || {};
    return Array.from(new Set([...Object.keys(current), ...Object.keys(approved)])).map((key) => ({
      key,
      before: current[key],
      after: approved[key]
    }));
  }, [data]);

  async function submit() {
    if (!signerName.trim()) {
      setError("Signer name is required.");
      return;
    }
    if (!signature) {
      setError("A digital signature is required.");
      return;
    }
    setSigning(true);
    setError("");
    try {
      const payload = await apiRequest(`/api/contracts/change-orders/${changeOrderId}/sign`, {
        method: "POST",
        body: {
          token,
          signer_name: signerName.trim(),
          signature_data_url: signature
        }
      });
      setResult(payload);
      await load();
    } catch (err) {
      setError(err.message || "Failed to sign the change order.");
    } finally {
      setSigning(false);
    }
  }

  return (
    <main className="min-h-screen bg-[radial-gradient(circle_at_top,#eff2ea,transparent_34%),linear-gradient(180deg,#f6f4ee_0%,#ece6db_100%)] px-4 py-8 text-ink md:px-8">
      <div className="mx-auto max-w-4xl rounded-[36px] border border-white/75 bg-white/90 p-6 shadow-[0_32px_80px_rgba(34,44,62,0.12)] backdrop-blur md:p-8">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-4 border-b border-ink/8 pb-6">
          <div>
            <div className="text-[11px] uppercase tracking-[0.34em] text-ink/45">Change Order</div>
            <h1 className="mt-3 text-3xl font-semibold tracking-[-0.04em]">Approved contract update</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-ink/62">Review the approved changes carefully. Only the signed change order should alter the original agreement.</p>
          </div>
          <StatusBadge value={data?.status || "loading"} />
        </div>

        {loading ? <LoadingBlock label="Loading change order..." /> : null}
        {error ? <InlineNotice tone="error">{error}</InlineNotice> : null}
        {result ? <InlineNotice tone="success">Signed by {result.signer_name} at {result.signed_at}.</InlineNotice> : null}

        {!loading && data ? (
          <div className="grid gap-6 lg:grid-cols-[1.05fr_0.95fr]">
            <section className="space-y-5">
              <div className="rounded-[28px] border border-ink/8 bg-[#fffdf8] p-5">
                <h2 className="text-xl font-semibold">Requested update</h2>
                <p className="mt-3 text-sm leading-7 text-ink/72">{data.message || "No client note was provided."}</p>
                {data.provider_message ? <p className="mt-3 text-sm leading-7 text-ink/68"><strong className="text-ink">Provider note:</strong> {data.provider_message}</p> : null}
              </div>

              <div className="rounded-[28px] border border-ink/8 bg-white p-5">
                <h2 className="text-xl font-semibold">Term changes</h2>
                <div className="mt-4 space-y-3">
                  {fields.map((field) => (
                    <div key={field.key} className="rounded-[20px] border border-ink/6 bg-sand/40 px-4 py-4">
                      <div className="text-xs font-semibold uppercase tracking-[0.18em] text-ink/46">{field.key.replaceAll("_", " ")}</div>
                      <div className="mt-3 grid gap-3 md:grid-cols-2">
                        <div className="rounded-[16px] bg-white px-3 py-3 text-sm text-ink/68">
                          <div className="mb-1 text-[11px] uppercase tracking-[0.16em] text-ink/42">Current</div>
                          <div>{stringifyValue(field.before)}</div>
                        </div>
                        <div className="rounded-[16px] bg-[#f0f6ed] px-3 py-3 text-sm text-ink/82">
                          <div className="mb-1 text-[11px] uppercase tracking-[0.16em] text-ink/42">Approved update</div>
                          <div>{stringifyValue(field.after)}</div>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </section>

            <aside className="space-y-5">
              <div className="rounded-[28px] border border-ink/8 bg-white p-5">
                <div className="text-[11px] uppercase tracking-[0.28em] text-ink/45">Signature</div>
                {data.signature?.signed_at ? (
                  <InlineNotice tone="success">This change order was already signed by {data.signature.signer_name || "the client"} on {data.signature.signed_at}.</InlineNotice>
                ) : (
                  <div className="mt-4 space-y-4">
                    <label className="block">
                      <div className="mb-2 text-sm font-medium text-ink/72">Signer name</div>
                      <input
                        className="w-full rounded-[18px] border border-ink/10 bg-[#fffdf8] px-4 py-3 text-sm outline-none transition focus:border-ink/25"
                        value={signerName}
                        onChange={(event) => setSignerName(event.target.value)}
                        placeholder="Enter your full name"
                      />
                    </label>
                    <SignaturePad onChange={(dataUrl) => setSignature(dataUrl)} />
                    <ActionButton type="button" className="w-full" onClick={submit} disabled={signing}>
                      {signing ? "Submitting signature..." : "Sign change order"}
                    </ActionButton>
                  </div>
                )}
              </div>
            </aside>
          </div>
        ) : null}
      </div>
    </main>
  );
}

function stringifyValue(value) {
  if (Array.isArray(value)) return value.join(", ") || "-";
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
