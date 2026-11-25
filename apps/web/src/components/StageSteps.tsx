import type { Stage } from '../api/types'
import { STAGE_LABELS, STAGE_ORDER } from '../lib/format'

export function StageSteps({ stage, closed }: { stage: Stage; closed: boolean }) {
  const current = STAGE_ORDER.indexOf(stage === 'A5.requery' ? 'A5' : stage)
  return (
    <ol className="steps">
      {STAGE_ORDER.map((step, i) => {
        const state = closed || i < current ? 'done' : i === current ? 'current' : 'todo'
        const label = i === current && stage === 'A5.requery' ? STAGE_LABELS['A5.requery'] : STAGE_LABELS[step]
        return (
          <li key={step} className={`step step-${state}`}>
            <span className="step-code">{step.replace('.proposed', '').replace('.confirmed', '')}</span>
            <span>{label}</span>
          </li>
        )
      })}
    </ol>
  )
}
