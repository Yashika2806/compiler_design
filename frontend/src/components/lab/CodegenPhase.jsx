import { useMemo } from 'react'
import usePlayer from './usePlayer.js'

const KIND = {
  start: 'TARGET MACHINE',
  data: 'DATA SECTION',
  move: 'MOVE',
  arith: 'ARITHMETIC',
  compare: 'COMPARE',
  branch: 'JUMP',
  label: 'LABEL',
  call: 'FUNCTION CALL',
  ret: 'RETURN',
}

const FALLBACK = [{ kind: 'start', title: '', description: '', tac_index: -1, asm: [] }]

const asmColor = (l) =>
  /^\S/.test(l) ? '#7c3aed' : /^\s+(JMP|JE|CALL|RET)\b/.test(l) ? '#c2410c' : 'inherit'

export default function CodegenPhase({ data }) {
  const steps = useMemo(() => (data?.steps?.length ? data.steps : FALLBACK), [data])
  const errors = data?.errors || []
  const tac = data?.tac || []
  const stats = data?.stats || { tac: 0, asm: 0, registers: 0, data: 0 }
  const lastIdx = steps.length - 1
  const playable = useMemo(() => steps.map((_, i) => i), [steps])

  const pl = usePlayer(playable, lastIdx, 1)
  const { cur, playing, setPlaying, setCur, speed, setSpeed, nextOf, prevOf, finished } = pl

  if (errors.length) {
    return (
      <section className="lab-card" id="phase-6">
        <div className="lab-card-head">
          <span className="phase-badge on">6</span>
          <h2>Code Generation</h2>
        </div>
        <div className="issue-box"><div className="issue error"><b>error</b> {errors.join(' ')}</div></div>
      </section>
    )
  }

  const step = cur >= 0 ? steps[cur] : null
  const asmLines = step ? steps.slice(0, cur + 1).flatMap((s) => s.asm) : []
  const newCount = step ? step.asm.length : 0

  return (
    <section className="lab-card" id="phase-6">
      <div className="lab-card-head">
        <span className="phase-badge on">6</span>
        <h2>Code Generation</h2>
        <div className="head-stats">
          <span className="stat-chip">{stats.tac} → {stats.asm} instructions</span>
          <span className="stat-chip">{stats.registers} registers</span>
          <span className="stat-chip">{stats.data} data items</span>
          <span className="stat-chip">{steps.length} steps</span>
        </div>
      </div>
      <p className="lab-hint">
        The code generator turns each optimized three-address line into machine-style instructions.
        The CPU can only calculate on registers, so values are loaded, used, then stored back.
        Green lines were just generated.
      </p>

      <div className="controls">
        <button onClick={() => { setPlaying(false); setCur(-1) }}>⏮ Restart</button>
        <button onClick={() => { setPlaying(false); setCur(prevOf) }} disabled={cur < 0}>◀ Back</button>
        <button className="primary" onClick={() => {
          if (finished) { setCur(-1); setPlaying(true) } else setPlaying(!playing)
        }}>{playing ? '⏸ Pause' : finished ? '↻ Replay' : '▶ Play'}</button>
        <button onClick={() => { setPlaying(false); setCur(nextOf) }} disabled={finished}>Next ▶</button>
        <button onClick={() => { setPlaying(false); setCur(lastIdx) }} disabled={finished}>⏭ Skip to end</button>
        <label className="speed">Speed
          <input type="range" min="1" max="5" value={speed} onChange={(e) => setSpeed(+e.target.value)} />
          <span>{speed}/sec</span>
        </label>
      </div>
      <div className="progress"><div style={{ width: `${((cur + 1) / steps.length) * 100}%` }} /></div>

      <div className="lex-grid">
        <div>
          <h3 className="sub">Optimized code from Phase 5 <span className="muted">({tac.length})</span></h3>
          <p className="sub-note">The highlighted line is being translated now.</p>
          <div className="token-table-box" style={{ padding: 8, fontFamily: 'monospace', fontSize: 13 }}>
            {tac.map((t, i) => (
              <div key={i} style={{
                display: 'flex', gap: 12, padding: '2px 6px',
                paddingLeft: t.op === 'label' ? 6 : 22,
                color: t.op === 'label' ? '#7c3aed' : t.op === 'goto' || t.op === 'ifFalse' ? '#c2410c' : 'inherit',
                fontWeight: t.op === 'label' ? 700 : 400,
                background: step && step.tac_index === i ? '#dcfce7' : 'transparent',
              }}>
                <span style={{ color: '#94a3b8', width: 22 }}>{i + 1}</span>
                <span>{t.text}</span>
              </div>
            ))}
          </div>
        </div>

        <div>
          <h3 className="sub">Assembly so far <span className="muted">({asmLines.length} lines)</span></h3>
          <p className="sub-note">New lines are highlighted.</p>
          <div className="token-table-box" style={{ padding: 8, fontFamily: 'monospace', fontSize: 13, whiteSpace: 'pre' }}>
            {!step && <p className="muted" style={{ whiteSpace: 'normal' }}>Press <b>Play</b> or <b>Next</b> to start generating code.</p>}
            {asmLines.map((l, i) => (
              <div key={i} style={{
                color: asmColor(l),
                fontWeight: /^\S/.test(l) ? 700 : 400,
                background: i >= asmLines.length - newCount ? '#dcfce7' : 'transparent',
              }}>{l}</div>
            ))}
          </div>
        </div>
      </div>

      <h3 className="sub" style={{ marginTop: 14 }}>
        What the code generator is doing{step ? ` (step ${cur + 1} of ${steps.length})` : ''}
      </h3>
      <div className="scan-log fast">
        {!step && <p className="muted">Press <b>Play</b> or <b>Next</b> to start.</p>}
        {step && (
          <div key={cur}>
            <div className="log-top">
              <span className="pill pk-reduce">{KIND[step.kind] || step.kind}</span>
              {step.tac && <code className="lexeme">{step.tac}</code>}
              <span className="muted">{step.title}</span>
            </div>
            <p className="log-msg">{step.description}</p>
          </div>
        )}
      </div>

      {finished && (
        <div className="summary">
          <b>Code generation complete.</b> {stats.tac} three-address instructions became {stats.asm} assembly
          instructions using {stats.registers} registers.
          <pre style={{ fontSize: 12, marginTop: 10 }}>{(data.asm || []).join('\n')}</pre>
          <div className="muted" style={{ marginTop: 6 }}>
            All 6 phases are done. Your source code has gone from text to target code. 🎉
          </div>
        </div>
      )}
    </section>
  )
}