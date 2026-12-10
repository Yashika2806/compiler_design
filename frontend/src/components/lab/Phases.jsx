import { PHASES } from './phaseConfig';

export { PHASES };

export function PhasePipeline({ available }) {
  const go = (n) => document.getElementById(`phase-${n}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  return (
    <div className="pipeline">
      {PHASES.map((p, i) => {
        const ready = available.includes(p.key)
        return (
          <div key={p.key} className="pipe-wrap">
            <button className={'pipe-item' + (ready ? ' ready' : '')} onClick={() => go(p.n)}>
              <span className="pipe-num">{p.n}</span>
              <span className="pipe-name">{p.name}</span>
              <span className="pipe-sub">{p.short}</span>
            </button>
            {i < PHASES.length - 1 && <span className="pipe-arrow">›</span>}
          </div>
        )
      })}
    </div>
  )
}

export function PhasePlaceholder({ phase }) {
  return (
    <section className="lab-card locked" id={`phase-${phase.n}`}>
      <div className="lab-card-head">
        <span className="phase-badge">{phase.n}</span>
        <h2>{phase.name}</h2>
      </div>
      <p className="lab-hint">Will show: {phase.soon}</p>
    </section>
  )
}