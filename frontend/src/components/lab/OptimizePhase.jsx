import { useMemo } from 'react'
import usePlayer from './usePlayer.js'

const KIND = {
  start: 'START',
  propagate: 'CONSTANT PROPAGATION',
  fold: 'CONSTANT FOLDING',
  strength: 'STRENGTH REDUCTION',
  merge: 'COPY ELIMINATION',
  dead: 'DEAD CODE REMOVAL',
}

const FALLBACK = [{ kind: 'start', title: '', description: '', code: [] }]

const rowColor = (op) =>
  op === 'label' ? '#7c3aed' : op === 'goto' || op === 'ifFalse' ? '#c2410c' : 'inherit'

export default function OptimizePhase({ data }) {
  const steps = useMemo(() => (data?.steps?.length ? data.steps : FALLBACK), [data])
  const errors = data?.errors || []
  const stats = data?.stats || { before: 0, after: 0, changes: 0 }
  const lastIdx = steps.length - 1
  const playable = useMemo(() => steps.map((_, i) => i), [steps])

  const pl = usePlayer(playable, lastIdx, 1)
  const { cur, playing, setPlaying, setCur, speed, setSpeed, nextOf, prevOf, finished } = pl

  if (errors.length) {
    return (
      <section className="lab-card" id="phase-5">
        <div className="lab-card-head">
          <span className="phase-badge on">5</span>
          <h2>Code Optimization</h2>
        </div>
        <div className="issue-box"><div className="issue error"><b>error</b> {errors.join(' ')}</div></div>
      </section>
    )
  }

  const step = cur >= 0 ? steps[cur] : null

  return (
    <section className="lab-card" id="phase-5">
      <div className="lab-card-head">
        <span className="phase-badge on">5</span>
        <h2>Code Optimization</h2>
        <div className="head-stats">
          <span className="stat-chip">{stats.before} → {stats.after} instructions</span>
          <span className="stat-chip">{stats.changes} changes</span>
        </div>
      </div>
      <p className="lab-hint">
        The optimizer rewrites the three-address code so it does the same job with less work.
        Green lines were just changed. Red lines are about to be removed.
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
          <h3 className="sub">Code at this step {step ? <span className="muted">({step.code.length} lines)</span> : null}</h3>
          <p className="sub-note">Green = changed, red = removed.</p>
          <div className="token-table-box" style={{ padding: 8, fontFamily: 'monospace', fontSize: 13 }}>
            {!step && <p className="muted">Press <b>Play</b> or <b>Next</b> to start optimizing.</p>}
            {step && step.code.map((ins, i) => (
              <div key={i} style={{
                display: 'flex', gap: 12, padding: '2px 6px',
                paddingLeft: ins.op === 'label' ? 6 : 22,
                color: rowColor(ins.op),
                fontWeight: ins.op === 'label' ? 700 : 400,
                background: ins.mark === 'changed' ? '#dcfce7' : ins.mark === 'removed' ? '#fee2e2' : 'transparent',
                textDecoration: ins.mark === 'removed' ? 'line-through' : 'none',
              }}>
                <span style={{ color: '#94a3b8', width: 22 }}>{i + 1}</span>
                <span>{ins.text}</span>
              </div>
            ))}
          </div>
        </div>

        <div>
          <h3 className="sub">What the optimizer is doing{step ? ` (step ${cur + 1} of ${steps.length})` : ''}</h3>
          <p className="sub-note">Shows which optimization is applied and why it is safe.</p>
          <div className="scan-log fast">
            {!step && <p className="muted">Press <b>Play</b> or <b>Next</b> to start.</p>}
            {step && (
              <div key={cur}>
                <div className="log-top">
                  <span className="pill pk-reduce">{KIND[step.kind] || step.kind}</span>
                  <span className="muted">{step.title}</span>
                </div>
                <p className="log-msg">{step.description}</p>
              </div>
            )}
          </div>
        </div>
      </div>

      {finished && (
        <div className="summary">
          <b>Optimization complete.</b> {stats.before} instructions became {stats.after}
          {' '}({stats.changes} changes).
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, marginTop: 10 }}>
            <div>
              <div className="muted">BEFORE</div>
              <pre style={{ fontSize: 12, margin: 0 }}>{(data.original || []).join('\n')}</pre>
            </div>
            <div>
              <div className="muted">AFTER</div>
              <pre style={{ fontSize: 12, margin: 0 }}>{(data.final || []).join('\n')}</pre>
            </div>
          </div>
          <div className="muted" style={{ marginTop: 6 }}>
            The code is now ready for Phase 6 (code generation).
          </div>
        </div>
      )}
    </section>
  )
}