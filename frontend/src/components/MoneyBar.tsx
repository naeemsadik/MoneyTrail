// Where the disputed money is now: the figures, and the same figures as one bar. Nothing here moves, because people read it under pressure.
import type { Amounts } from '../types'
import { taka } from '../ui'

const PARTS: [keyof Amounts, string, string, string][] = [
  ['frozen', 'Frozen for good', 'text-safe', 'bg-safe'], ['returned', 'Came back', 'text-safe', 'bg-safe/50'], ['temporary', 'Frozen for now', 'text-gold', 'bg-gold'],
  ['moving', 'Can still move', 'text-lost', 'bg-lost/45'], ['lost', 'Taken as cash', 'text-lost', 'bg-lost'], ['unseen', 'Beyond our view', 'text-hidden', 'bg-hidden/60'],
]

export function MoneyBar({ amounts, noTheft }: { amounts: Amounts; noTheft: boolean }) {
  // Without a theft the money is where it belongs: nothing is in danger and nothing was to be saved.
  const shown = noTheft ? [] : PARTS.filter(([key]) => key === 'frozen' || amounts[key])
  return (
    <div>
      <dl className="flex flex-wrap gap-x-10 gap-y-3">
        <div><dt className="text-xs text-soft">Disputed</dt><dd className="text-2xl font-semibold tracking-tight">{taka(amounts.stolen)}</dd></div>
        {shown.map(([key, name, text, fill]) => (
          <div key={key}>
            <dt className="flex items-center gap-1.5 text-xs text-soft"><span aria-hidden className={`size-2 rounded-full ${fill}`} />{name}</dt>
            <dd className={`text-2xl font-semibold tracking-tight ${text}`}>{taka(amounts[key])}</dd>
          </div>
        ))}
      </dl>
      {!noTheft && <div aria-hidden className="mt-4 flex h-2 gap-0.5 overflow-hidden rounded-full bg-ink/6">
        {shown.map(([key, , , fill]) => !!amounts[key] && <span key={key} className={fill} style={{ flexGrow: amounts[key], flexBasis: 0 }} />)}
      </div>}
    </div>
  )
}
