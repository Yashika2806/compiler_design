import { useMemo } from 'react'
import usePlayer from './usePlayer.js'

// Phase 3: replays the semantic checks and fills the symbol table step by step.
// Expected data shape (same as before, nothing to change in the backend):
//   data.steps = [{ title, description, codeSnippet, symbols: [{ name, type, scope, line }] }]
// Optional extras if you have them: data.issues = [{ line, col, message }], data.stats = { ... }

const FALLBACK = [{
  title: 'Semantic analysis initialization',
  description: 'Initializing symbol table scopes and checking declarations against the language rules.',
  codeSnippet: 'Starting semantic validation...',
  symbols: [],
}]

export default function SemanticPhase({ data, error }) {
  const steps = useMemo(() => (data?.steps?.length ? data.steps : FALLBACK), [data])
  const issues = data?.issues || []
  const lastIdx = steps.length - 1
  const playable = useMemo(() => steps.map((_, i) => i), [steps])

  const pl = usePlayer(playable, lastIdx, 1)
  const { cur, playing, setPlaying, setCur, speed, setSpeed, nextOf, prevOf, finished } = pl

  if (error) {
    return (
      <section className="lab-card" id="phase-3">
        <div className="lab-card-head">
          <span className="phase-badge on">3</span>
          <h2>Semantic Analysis</h2>
        </div>
        <div className="issue-box"><div className="issue error"><b>error</b> {error}</div></div>
      </section>
    )
  }

  const step = cur >= 0 ? steps[cur] : null
  const prevStep = cur > 0 ? steps[cur - 1] : null
  const symbols = step?.symbols || []
  const prevNames = new Set((prevStep?.symbols || []).map((s) => `${s.scope}:${s.name}`))
  const isNew = (s) => !prevNames.has(`${s.scope}:${s.name}`)

  const finalSymbols = steps[lastIdx]?.symbols || []
  const scopeCount = new Set(finalSymbols.map((s) => s.scope)).size

  return (
    <section className="lab-card" id="phase-3">
      <div className="lab-card-head">
        <span className="phase-badge on">3</span>
        <h2>Semantic Analysis</h2>
        <div className="head-stats">
          <span className="stat-chip">{finalSymbols.length} symbols</span>
          <span className="stat-chip">{scopeCount} scopes</span>
          <span className={'stat-chip' + (issues.length ? ' bad' : '')}>{issues.length} semantic errors</span>
          <span className="stat-chip">{steps.length} steps</span>
        </div>
      </div>
      <p className="lab-hint">
        The analyzer walks the syntax tree from Phase 2 and checks that the program makes sense:
        every name is declared before use, types match, and each name lives in the right scope.
        What it learns is stored in the symbol table.
      </p>

      {issues.length > 0 && (
        <div className="issue-box">
          {issues.map((iss, i) => (
            <div key={i} className="issue error">
              <b>semantic error</b> line {iss.line}{iss.col != null ? `, col ${iss.col}` : ''}: {iss.message}
            </div>
          ))}
        </div>
      )}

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
          <h3 className="sub">Symbol table &amp; scopes <span className="muted">({symbols.length})</span></h3>
          <p className="sub-note">Highlighted rows were added or checked in the current step.</p>
          <div className="token-table-box">
            <table className="token-table">
              <thead>
                <tr><th>Identifier</th><th>Type</th><th>Scope</th><th>Line</th></tr>
              </thead>
              <tbody>
                {symbols.length === 0 && (
                  <tr>
                    <td colSpan="4" className="muted" style={{ textAlign: 'center', padding: 18 }}>
                      {cur < 0 ? 'Press Play or Next to start the analysis.' : 'No symbols in scope yet.'}
                    </td>
                  </tr>
                )}
                {symbols.map((s, i) => (
                  <tr key={`${s.scope}-${s.name}-${i}`} className={isNew(s) ? 'latest' : ''}>
                    <td><code className="lexeme">{s.name}</code></td>
                    <td><span className="type-name t-KEYWORD">{s.type}</span></td>
                    <td className="muted">{s.scope}</td>
                    <td className="muted">{s.line}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div>
          <h3 className="sub">What the analyzer is doing{step ? ` (step ${cur + 1} of ${steps.length})` : ''}</h3>
          <p className="sub-note">
            Shows which check is running, why it passes, and how the symbol table changes.
          </p>
          <div className="scan-log fast">
            {!step && <p className="muted">Press <b>Play</b> or <b>Next</b> to start checking the program.</p>}
            {step && (
              <div key={cur}>
                <div className="log-top">
                  <span className="pill pk-reduce">SEMANTIC CHECK</span>
                  <span className="muted">{step.title}</span>
                </div>
                <p className="log-msg">{step.description}</p>
                {step.codeSnippet && (
                  <div className="outline"><pre>{step.codeSnippet}</pre></div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {finished && (
        <div className="summary">
          <b>Semantic analysis complete.</b> {finalSymbols.length} symbol(s) in {scopeCount} scope(s),
          {' '}{issues.length} semantic error(s).
          <div className="muted" style={{ marginTop: 6 }}>
            {issues.length === 0
              ? 'Every name is declared and every type matches, so the program is ready for Phase 4 (intermediate code).'
              : 'Semantic errors were found. A real compiler would stop here and report them.'}
          </div>
        </div>
      )}
    </section>
  )
}