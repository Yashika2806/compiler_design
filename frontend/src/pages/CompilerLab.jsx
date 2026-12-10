import { useEffect, useRef, useState } from 'react'
import { fetchLanguages, compileSource } from '../api.js'
import LexPhase from '../components/lab/LexPhase.jsx'
import SyntaxPhase from '../components/lab/SyntaxPhase.jsx'
import SemanticPhase from '../components/lab/SemanticPhase.jsx'
import IntermediateCode from '../components/lab/IntermediateCode.jsx'
import OptimizePhase from '../components/lab/OptimizePhase.jsx'
import CodegenPhase from '../components/lab/CodegenPhase.jsx'
import { PHASES, PhasePipeline, PhasePlaceholder } from '../components/lab/Phases.jsx'
import '../lab.css'

export default function CompilerLab() {
  const [languages, setLanguages] = useState([])
  const [langId, setLangId] = useState('c')
  const [source, setSource] = useState('')
  const [result, setResult] = useState(null)
  const [runId, setRunId] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const lastSample = useRef('')

  useEffect(() => {
    fetchLanguages()
      .then((list) => {
        setLanguages(list)
        const first = list.find((l) => l.id === 'c') || list[0]
        if (first) { setLangId(first.id); setSource(first.sample); lastSample.current = first.sample }
      })
      .catch((e) => setError(friendly(e)))
  }, [])

  function friendly(e) {
    return e.message === 'Failed to fetch'
      ? 'Cannot reach the backend at http://127.0.0.1:8000. Start it with: uvicorn api.main:app --reload (inside the backend folder).'
      : e.message
  }

  const isStock = (code) => languages.some((l) => (l.samples || []).some((x) => x.code === code) || l.sample === code)

  function changeLanguage(id) {
    setLangId(id)
    const lang = languages.find((l) => l.id === id)
    if (lang && (source.trim() === '' || isStock(source))) {
      setSource(lang.sample)
      lastSample.current = lang.sample
    }
    setResult(null)
  }

  function loadExample(index) {
    const lang = languages.find((l) => l.id === langId)
    const ex = lang && lang.samples && lang.samples[index]
    if (ex) { setSource(ex.code); lastSample.current = ex.code; setResult(null) }
  }

  async function run() {
    setError('')
    setLoading(true)
    try {
      const res = await compileSource(langId, source)
      setResult(res)
      setRunId((n) => n + 1)
      setTimeout(() => document.getElementById('phase-1')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50)
    } catch (e) {
      setError(friendly(e))
    } finally {
      setLoading(false)
    }
  }

  function onKeyDown(e) {
    if (e.key === 'Tab') {
      e.preventDefault()
      const t = e.target, s = t.selectionStart, en = t.selectionEnd
      setSource(source.slice(0, s) + '    ' + source.slice(en))
      requestAnimationFrame(() => { t.selectionStart = t.selectionEnd = s + 4 })
    } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault()
      run()
    }
  }

  const lang = languages.find((l) => l.id === langId)

  return (
    <div className="main lab-main">
      <h1>Compiler Lab</h1>
      <p className="subtitle">Type code, press Compile, and watch every phase of the compiler work on it, step by step.</p>

      <div className="lab-card">
        <div className="toolbar">
          <label>Language
            <select value={langId} onChange={(e) => changeLanguage(e.target.value)} disabled={!languages.length}>
              {languages.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
          </label>
          {lang && <span className="muted">{lang.notes}</span>}
          <select className="examples" value="" onChange={(e) => e.target.value !== '' && loadExample(+e.target.value)}
                  disabled={!lang}>
            <option value="">Load an example…</option>
            {lang && (lang.samples || []).map((x, i) => <option key={x.name} value={i}>{x.name}</option>)}
          </select>
          <button className="primary big" onClick={run} disabled={loading || !source.trim()}>
            {loading ? 'Compiling…' : '▶ Compile'}
          </button>
          <span className="muted">Ctrl + Enter also works</span>
        </div>
        <textarea
          className="editor"
          value={source}
          spellCheck={false}
          onChange={(e) => setSource(e.target.value)}
          onKeyDown={onKeyDown}
          rows={14}
          placeholder="Write or paste your code here…"
        />
        {error && <div className="issue-box"><div className="issue error">{error}</div></div>}
        <details className="support">
          <summary>What does this compiler support?</summary>
          <div className="support-grid">
            <div>
              <h4>C (core subset)</h4>
              <ul>
                <li>functions, variables, pointers, arrays, initializer lists</li>
                <li>if / else, while, do-while, for, switch, break, continue, return</li>
                <li>all C operators with correct precedence, casts, sizeof</li>
                <li>struct (definitions, nested use, pointers) and typedef</li>
                <li>#include / #define lines (recorded, handled before parsing)</li>
              </ul>
            </div>
            <div>
              <h4>C++ (adds)</h4>
              <ul>
                <li>bool, auto, references (int &amp;x), default arguments</li>
                <li>using namespace, std::cout, std::string, &lt;&lt; and &gt;&gt; chains</li>
                <li>classes: public / private / protected, methods, const methods</li>
                <li>constructors with initializer lists, destructors, this, Class::method</li>
              </ul>
              <h4 style={{ marginTop: 8 }}>Not supported yet</h4>
              <ul>
                <li>union, enum, inheritance, templates, namespaces, new / delete, try / catch, goto</li>
              </ul>
            </div>
          </div>
        </details>
      </div>

      <PhasePipeline available={result ? result.available_phases : []} />

      {/* Phase 1: Lexical Analysis */}
      {result && <LexPhase key={runId} data={result.phases.lexical} source={source} />}
      {!result && (
        <section className="lab-card locked" id="phase-1">
          <div className="lab-card-head"><span className="phase-badge">1</span><h2>Lexical Analysis</h2></div>
          <p className="lab-hint">Press Compile to see your code being broken into tokens, one by one.</p>
        </section>
      )}

      {/* Phases 2 to 6 */}
      {PHASES.slice(1).map((p) => {
        if (p.key === 'syntax') {
          return result && result.phases?.syntax ? (
            <SyntaxPhase key={`syn-${runId}`} data={result.phases.syntax} tokens={result.phases.lexical.tokens} />
          ) : (
            <PhasePlaceholder key={p.key} phase={p} />
          )
        }

        if (p.key === 'semantic') {
          return result && result.phases?.semantic ? (
            <SemanticPhase key={`sem-${runId}`} data={result.phases.semantic} />
          ) : (
            <PhasePlaceholder key={p.key} phase={p} />
          )
        }

        if (p.key === 'intermediate') {
          return result && result.phases?.intermediate ? (
            <IntermediateCode key={`ic-${runId}`} data={result.phases.intermediate} />
          ) : (
            <PhasePlaceholder key={p.key} phase={p} />
          )
        }

        if (p.key === 'optimize') {
          return result && result.phases?.optimize ? (
            <OptimizePhase key={`opt-${runId}`} data={result.phases.optimize} />
          ) : (
            <PhasePlaceholder key={p.key} phase={p} />
          )
        }

        if (p.key === 'codegen') {
          return result && result.phases?.codegen ? (
            <CodegenPhase key={`cg-${runId}`} data={result.phases.codegen} />
          ) : (
            <PhasePlaceholder key={p.key} phase={p} />
          )
        }

        return <PhasePlaceholder key={p.key} phase={p} />
      })}
    </div>
  )
}