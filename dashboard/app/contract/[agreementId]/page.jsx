"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";

import SignaturePad from "@/components/signature-pad";
import { ActionButton, InlineNotice, LoadingBlock, StatusBadge } from "@/components/ui";
import { apiRequest } from "@/lib/api";

export default function ContractWindowPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const agreementId = String(params?.agreementId || "");
  const token = String(searchParams.get("token") || "");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [signing, setSigning] = useState(false);
  const [signerName, setSignerName] = useState("");
  const [signature, setSignature] = useState("");
  const [signResult, setSignResult] = useState(null);
  const handleSignatureChange = useCallback((dataUrl) => setSignature(dataUrl), []);

  const loadContract = useCallback(async () => {
    if (!agreementId || !token) {
      setError("Contract token is missing.");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const payload = await apiRequest(`/api/contracts/${agreementId}?token=${encodeURIComponent(token)}`);
      setData(payload);
    } catch (err) {
      setError(err.message || "Failed to load the contract.");
    } finally {
      setLoading(false);
    }
  }, [agreementId, token]);

  useEffect(() => {
    loadContract();
  }, [loadContract]);

  const readiness = useMemo(() => data?.contract_context?.readiness || {}, [data]);
  const brief = useMemo(() => data?.contract_context?.client_brief || {}, [data]);
  const ambiguity = useMemo(() => data?.contract_context?.ambiguity_prevention || {}, [data]);
  const assumptions = useMemo(() => data?.contract_context?.assumption_detection || {}, [data]);
  const engagementPolicy = useMemo(() => data?.contract_context?.engagement_policy || {}, [data]);
  const consentChecklist = useMemo(() => data?.contract_context?.consent_checklist || [], [data]);
  const obligations = useMemo(() => assumptions.obligations || {}, [assumptions]);

  async function submitSignature() {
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
      const payload = await apiRequest(`/api/contracts/${agreementId}/sign`, {
        method: "POST",
        body: {
          token,
          signer_name: signerName.trim(),
          signature_data_url: signature
        }
      });
      setSignResult(payload);
      await loadContract();
    } catch (err) {
      setError(err.message || "Failed to sign the contract.");
    } finally {
      setSigning(false);
    }
  }

  return (
    <main className="min-h-screen bg-[radial-gradient(circle_at_top,#f6efe2,transparent_36%),linear-gradient(180deg,#f4efe8_0%,#efe7dc_100%)] px-4 py-8 text-ink md:px-8">
      <div className="mx-auto max-w-5xl">
        <div className="rounded-[36px] border border-white/75 bg-white/88 p-5 shadow-[0_32px_80px_rgba(34,44,62,0.12)] backdrop-blur md:p-8">
          <div className="mb-6 flex flex-col gap-4 border-b border-ink/8 pb-6 md:flex-row md:items-end md:justify-between">
            <div>
              <div className="text-[11px] uppercase tracking-[0.34em] text-ink/45">Contract Window</div>
              <h1 className="mt-3 text-3xl font-semibold tracking-[-0.04em]">{data?.business_name || "Agreement review"}</h1>
              <p className="mt-2 max-w-3xl text-sm leading-6 text-ink/62">
                Review the final contract version, the negotiated updates, and the pre-signing explanation before submitting a digital signature.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <StatusBadge value={data?.state || "loading"} />
              <div className="rounded-full bg-sand px-4 py-2 text-xs font-semibold uppercase tracking-[0.18em] text-ink/64">Agreement {agreementId}</div>
            </div>
          </div>

          {loading ? <LoadingBlock label="Loading contract..." /> : null}
          {error ? <InlineNotice tone="error">{error}</InlineNotice> : null}
          {signResult ? <InlineNotice tone="success">Signed by {signResult.signer_name} at {signResult.signed_at}.</InlineNotice> : null}

          {!loading && data ? (
            <div className="grid gap-6 xl:grid-cols-[1.1fr_0.9fr]">
              <section className="space-y-5">
                <div className="rounded-[28px] border border-ink/8 bg-[#fffdf8] p-5">
                  <div className="text-[11px] uppercase tracking-[0.28em] text-ink/45">Plain-Language Brief</div>
                  <h2 className="mt-3 text-xl font-semibold">{brief.headline || data.contract_context?.headline}</h2>
                  <p className="mt-2 text-sm leading-6 text-ink/68">{brief.explanation || data.contract_context?.summary}</p>
                  {(brief.key_points || []).length ? (
                    <div className="mt-4 space-y-2">
                      {(brief.key_points || []).map((item) => (
                        <div key={item} className="rounded-[18px] bg-sand/60 px-4 py-3 text-sm text-ink/82">
                          {item}
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>

                {(data.contract_context?.sections || []).map((section) => (
                  <section key={section.title} className="rounded-[28px] border border-ink/8 bg-white p-5">
                    <h3 className="text-lg font-semibold">{section.title}</h3>
                    {section.body ? <p className="mt-3 text-sm leading-7 text-ink/74">{section.body}</p> : null}
                    {(section.items || []).length ? (
                      <div className="mt-4 space-y-2">
                        {section.items.map((item) => (
                          <div key={item} className="rounded-[18px] border border-ink/6 bg-sand/40 px-4 py-3 text-sm leading-6 text-ink/82">
                            {item}
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </section>
                ))}

                {(ambiguity.flags || []).length || (assumptions.flags || []).length ? (
                  <section className="rounded-[28px] border border-ink/8 bg-white p-5">
                    <h3 className="text-lg font-semibold">Ambiguity And Assumption Review</h3>
                    {(ambiguity.flags || []).length ? (
                      <div className="mt-4 space-y-2">
                        {ambiguity.flags.map((item) => (
                          <div key={item} className="rounded-[18px] border border-[#ecd6ab] bg-[#fff7e4] px-4 py-3 text-sm leading-6 text-[#8f6111]">
                            {item}
                          </div>
                        ))}
                      </div>
                    ) : null}
                    {(assumptions.flags || []).length ? (
                      <div className="mt-4 space-y-2">
                        {assumptions.flags.map((item) => (
                          <div key={item} className="rounded-[18px] border border-ink/8 bg-sand/45 px-4 py-3 text-sm leading-6 text-ink/78">
                            {item}
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </section>
                ) : null}

                {(consentChecklist || []).length || Object.values(obligations || {}).some((items) => (items || []).length) ? (
                  <section className="rounded-[28px] border border-ink/8 bg-white p-5">
                    <h3 className="text-lg font-semibold">Responsibilities And Consent</h3>
                    {(obligations.service_provider || []).length ? (
                      <div className="mt-4">
                        <div className="text-xs font-semibold uppercase tracking-[0.24em] text-ink/45">Service Provider Duties</div>
                        <div className="mt-3 space-y-2">
                          {(obligations.service_provider || []).map((item) => (
                            <div key={item} className="rounded-[18px] border border-ink/6 bg-sand/40 px-4 py-3 text-sm leading-6 text-ink/82">
                              {item}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {(obligations.client || []).length ? (
                      <div className="mt-4">
                        <div className="text-xs font-semibold uppercase tracking-[0.24em] text-ink/45">Client Duties</div>
                        <div className="mt-3 space-y-2">
                          {(obligations.client || []).map((item) => (
                            <div key={item} className="rounded-[18px] border border-ink/6 bg-sand/40 px-4 py-3 text-sm leading-6 text-ink/82">
                              {item}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {(obligations.shared_dependencies || []).length ? (
                      <div className="mt-4">
                        <div className="text-xs font-semibold uppercase tracking-[0.24em] text-ink/45">Shared Dependencies</div>
                        <div className="mt-3 space-y-2">
                          {(obligations.shared_dependencies || []).map((item) => (
                            <div key={item} className="rounded-[18px] border border-ink/6 bg-sand/40 px-4 py-3 text-sm leading-6 text-ink/82">
                              {item}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {(obligations.exclusions || []).length ? (
                      <div className="mt-4">
                        <div className="text-xs font-semibold uppercase tracking-[0.24em] text-ink/45">Exclusions</div>
                        <div className="mt-3 space-y-2">
                          {(obligations.exclusions || []).map((item) => (
                            <div key={item} className="rounded-[18px] border border-[#ecd6ab] bg-[#fff7e4] px-4 py-3 text-sm leading-6 text-[#8f6111]">
                              {item}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    {(consentChecklist || []).length ? (
                      <div className="mt-4">
                        <div className="text-xs font-semibold uppercase tracking-[0.24em] text-ink/45">Consent Checklist</div>
                        <div className="mt-3 space-y-2">
                          {(consentChecklist || []).map((item) => (
                            <div key={item} className="rounded-[18px] bg-sand/55 px-4 py-3 text-sm leading-6 text-ink/82">
                              {item}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </section>
                ) : null}
              </section>

              <aside className="space-y-5">
                <section className="rounded-[28px] border border-ink/8 bg-white p-5">
                  <div className="text-[11px] uppercase tracking-[0.28em] text-ink/45">Signing Readiness</div>
                  <div className="mt-3 flex items-center gap-3">
                    <StatusBadge value={readiness.ready ? "clear" : "attention"} />
                    <div className="text-sm text-ink/62">Score {Number(readiness.score || 0).toFixed(2)}</div>
                  </div>
                  {(readiness.pending_items || []).length ? (
                    <div className="mt-4 space-y-2">
                      {readiness.pending_items.map((item) => (
                        <div key={item} className="rounded-[18px] border border-[#ecd6ab] bg-[#fff7e4] px-4 py-3 text-sm leading-6 text-[#8f6111]">
                          {item}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="mt-4 text-sm leading-6 text-ink/68">This contract version is marked ready for signature. The final reviewed terms below are the ones that will govern the engagement.</p>
                  )}
                  {(readiness.risk_flags || []).length ? (
                    <div className="mt-4 space-y-2">
                      {readiness.risk_flags.map((item) => (
                        <div key={item} className="rounded-[18px] border border-ink/8 bg-sand/45 px-4 py-3 text-sm leading-6 text-ink/78">
                          {item}
                        </div>
                      ))}
                    </div>
                  ) : null}
                </section>

                {(ambiguity.questions || []).length || (assumptions.questions || []).length || engagementPolicy.guidance ? (
                  <section className="rounded-[28px] border border-ink/8 bg-white p-5">
                    <div className="text-[11px] uppercase tracking-[0.28em] text-ink/45">Clarification Guidance</div>
                    {(ambiguity.questions || []).length ? (
                      <div className="mt-4 space-y-2">
                        {ambiguity.questions.map((item) => (
                          <div key={item} className="rounded-[18px] bg-sand/55 px-4 py-3 text-sm leading-6 text-ink/82">
                            {item}
                          </div>
                        ))}
                      </div>
                    ) : null}
                    {(assumptions.questions || []).length ? (
                      <div className="mt-4 space-y-2">
                        {assumptions.questions.map((item) => (
                          <div key={item} className="rounded-[18px] bg-sand/40 px-4 py-3 text-sm leading-6 text-ink/78">
                            {item}
                          </div>
                        ))}
                      </div>
                    ) : null}
                    {engagementPolicy.guidance ? <p className="mt-4 text-sm leading-6 text-ink/68">{engagementPolicy.guidance}</p> : null}
                  </section>
                ) : null}

                <section className="rounded-[28px] border border-ink/8 bg-white p-5">
                  <div className="text-[11px] uppercase tracking-[0.28em] text-ink/45">Digital Signature</div>
                  {data.signing?.signed_at ? (
                    <div className="mt-4 space-y-3">
                      <InlineNotice tone="success">This contract was already signed by {data.signing.signer_name || "the client"} on {data.signing.signed_at}.</InlineNotice>
                    </div>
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
                      <SignaturePad onChange={handleSignatureChange} />
                      <ActionButton type="button" className="w-full" onClick={submitSignature} disabled={signing || !readiness.ready}>
                        {signing ? "Submitting signature..." : "Sign contract"}
                      </ActionButton>
                      {!readiness.ready ? <InlineNotice tone="warning">Signing is disabled until the unresolved contract items are cleared.</InlineNotice> : null}
                    </div>
                  )}
                </section>
              </aside>
            </div>
          ) : null}
        </div>
      </div>
    </main>
  );
}
