import { useState, useEffect, useRef } from "react";

export default function IntermediateCode({ data }) {
  const instrs = data?.instructions || [];
  const errors = data?.errors || [];
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const timer = useRef(null);

  // restart whenever new compile data arrives
  useEffect(() => { setStep(0); setPlaying(false); }, [data]);

  useEffect(() => {
    if (!playing) return;
    if (step >= instrs.length) { setPlaying(false); return; }
    timer.current = setTimeout(() => setStep((s) => s + 1), 1000 / speed);
    return () => clearTimeout(timer.current);
  }, [playing, step, speed, instrs.length]);

  if (errors.length) {
    return (
      <section className="lab-card" id="phase-4">
        <h3>4 &nbsp;Intermediate Code</h3>
        <p style={{ color: "#b91c1c" }}>{errors.join(" ")}</p>
      </section>
    );
  }
  if (!instrs.length) return null;

  const current = step > 0 ? instrs[step - 1] : null;
  const temps = new Set(instrs.map((i) => i.result).filter((r) => /^t\d+$/.test(r || ""))).size;
  const labels = instrs.filter((i) => i.op === "label").length;

  const rowColor = (op) =>
    op === "label" ? "#7c3aed" : op === "goto" || op === "ifFalse" ? "#c2410c" : "#0f172a";

  return (
    <section className="lab-card" id="phase-4">
      <div style={{ display: "flex", justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>4 &nbsp;Intermediate Code</h3>
        <small>{instrs.length} instructions · {temps} temporaries · {labels} labels</small>
      </div>
      <p style={{ fontSize: 12, color: "#64748b" }}>
        The generator walks the syntax tree and writes simple three-address code. Each line does only one thing.
      </p>

      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 12 }}>
        <button onClick={() => { setStep(0); setPlaying(false); }}>⏮ Restart</button>
        <button onClick={() => setStep((s) => Math.max(0, s - 1))}>◀ Back</button>
        <button onClick={() => { if (step >= instrs.length) setStep(0); setPlaying((p) => !p); }}>
          {playing ? "⏸ Pause" : step >= instrs.length ? "↻ Replay" : "▶ Play"}
        </button>
        <button onClick={() => setStep((s) => Math.min(instrs.length, s + 1))}>Next ▶</button>
        <button onClick={() => { setStep(instrs.length); setPlaying(false); }}>⏭ Skip to end</button>
        <span style={{ fontSize: 12 }}>Speed</span>
        <input type="range" min="0.5" max="5" step="0.5" value={speed} onChange={(e) => setSpeed(+e.target.value)} />
        <span style={{ fontSize: 12 }}>{speed}/sec</span>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
        <div>
          <div style={{ fontSize: 11, color: "#64748b", marginBottom: 4 }}>THREE-ADDRESS CODE ({step} OF {instrs.length})</div>
          <div style={{ fontFamily: "monospace", fontSize: 13, border: "1px solid #e2e8f0", borderRadius: 6, padding: 8, minHeight: 120 }}>
            {instrs.slice(0, step).map((ins, i) => (
              <div
                key={i}
                style={{
                  display: "flex", gap: 12, padding: "2px 6px",
                  marginLeft: ins.op === "label" ? 0 : 16,
                  color: rowColor(ins.op),
                  background: i === step - 1 ? "#dcfce7" : "transparent",
                  fontWeight: ins.op === "label" ? 700 : 400,
                }}
              >
                <span style={{ color: "#94a3b8", width: 24 }}>{i + 1}</span>
                <span>{ins.text}</span>
              </div>
            ))}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 11, color: "#64748b", marginBottom: 4 }}>
            WHAT THE GENERATOR IS DOING (STEP {step} OF {instrs.length})
          </div>
          <div style={{ border: "1px solid #e2e8f0", borderRadius: 6, padding: 12, minHeight: 120 }}>
            {current ? (
              <>
                <code style={{ background: "#f1f5f9", padding: "2px 6px" }}>{current.text}</code>
                <p style={{ marginTop: 10 }}>{current.note}</p>
                <small style={{ color: "#64748b" }}>Comes from source line {current.line}</small>
              </>
            ) : (
              <p style={{ color: "#64748b" }}>Press Play or Next to generate the first instruction.</p>
            )}
          </div>
        </div>
      </div>

      {step >= instrs.length && (
        <div style={{ marginTop: 12, background: "#ecfdf5", border: "1px solid #86efac", borderRadius: 6, padding: 10, fontSize: 13 }}>
          <b>Intermediate code complete.</b> {instrs.length} instructions using {temps} temporaries and {labels} labels.
          The program is ready for Phase 5 (optimization).
        </div>
      )}
    </section>
  );
}