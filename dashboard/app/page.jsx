import Link from "next/link";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-[radial-gradient(circle_at_top_left,_rgba(183,106,58,0.16),_transparent_22%),radial-gradient(circle_at_80%_12%,_rgba(26,86,77,0.16),_transparent_18%),linear-gradient(180deg,_#f7f0e6,_#edf3ee)] px-4 py-6 text-ink md:px-8 md:py-8">
      <section className="mx-auto max-w-7xl overflow-hidden rounded-[40px] border border-white/70 bg-white/72 p-8 shadow-panel backdrop-blur md:p-12">
        <div className="grid gap-10 lg:grid-cols-[1.1fr_0.9fr] lg:items-end">
          <div>
            <div className="text-[11px] uppercase tracking-[0.34em] text-ink/45">Vibe Architecture</div>
            <h1 className="mt-4 max-w-4xl font-serif text-5xl leading-[1.02] tracking-[-0.04em] md:text-7xl">
              Design your home like vibe coding, then move straight into build-ready execution.
            </h1>
            <p className="mt-6 max-w-2xl text-base leading-7 text-ink/66 md:text-lg">
              Tell the agent what you like. Drop room photos, sketches, PDFs, or rough measurements. Iterate on concepts, materials, layouts, and execution packages until you want to move forward.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link className="rounded-[20px] bg-ink px-5 py-3 text-sm font-semibold text-white" href="/studio">
                Open Studio
              </Link>
              <Link className="rounded-[20px] border border-ink/12 bg-white px-5 py-3 text-sm font-semibold text-ink" href="/login">
                Reviewer Console
              </Link>
            </div>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            {[
              ["Chat-first creation", "Drive the workflow through natural prompts instead of rigid forms."],
              ["Multimodal intake", "Combine photos, room notes, PDFs, measurements, and references in one workspace."],
              ["Construction package", "Turn approved design direction into a contractor-usable brief with assumptions and exclusions."],
              ["Protected handoff", "Client approval, reviewer QA, and contractor offer flow stay explicit."],
            ].map(([title, body]) => (
              <div key={title} className="rounded-[28px] border border-white/70 bg-[#fffaf4] p-5">
                <div className="text-lg font-semibold">{title}</div>
                <p className="mt-3 text-sm leading-6 text-ink/62">{body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>
    </main>
  );
}
