import { Link, useParams } from 'react-router-dom'
import { usePoll } from '../api'
import { MoneyMap } from '../components/MoneyMap'
import { Timeline } from '../components/Timeline'
import type { Amounts, CaseDetail } from '../types'
import { Badge, Card, Empty, Loading, Problem, StatusBadge, clock, dollars, taka } from '../ui'

const FIGURES: [keyof Amounts, string, string][] = [
  ['stolen', 'Disputed', 'text-ink'], ['frozen', 'Frozen for good', 'text-safe'], ['temporary', 'Frozen for now', 'text-gold'],
  ['lost', 'Taken as cash', 'text-lost'], ['moving', 'Can still move', 'text-lost'], ['unseen', 'Beyond our view', 'text-hidden'], ['returned', 'Came back', 'text-safe'],
]

function Figures({ amounts }: { amounts: Amounts }) {
  const shown = FIGURES.filter(([key]) => key === 'stolen' || key === 'frozen' || amounts[key])
  return (
    <dl className="flex flex-wrap gap-x-8 gap-y-3">
      {shown.map(([key, name, colour]) => (
        <div key={key}><dt className="text-xs text-soft">{name}</dt><dd className={`text-lg font-semibold ${colour}`}>{taka(amounts[key])}</dd></div>
      ))}
    </dl>
  )
}

export function Case() {
  const { id = '' } = useParams()
  const { data: c, error, reload } = usePoll<CaseDetail>(`/bank/cases/${encodeURIComponent(id)}`)
  if (!c) return <>{error ? <Problem error={error} /> : <Card><Loading /></Card>}</>
  return (
    <div className="space-y-4">
      <Problem error={error} />
      <div>
        <Link to="/" className="text-sm text-brand hover:underline">All cases</Link>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <h1 className="text-xl font-semibold tracking-tight">Case {c.city_case_id ?? '(being opened)'}</h1>
          <StatusBadge status={c.status} outcome={c.outcome} />
          {c.urgent && <Badge tone="lost">Urgent</Badge>}{c.unsure && <Badge tone="gold">Unsure</Badge>}
          <span className="ml-auto text-sm text-soft">{c.run_id}{c.city_now && `, city time ${clock(c.city_now)}`} · opened {clock(c.opened_at)}{c.closed_at && `, closed ${clock(c.closed_at)}`} · AI cost {dollars(c.cost_usd, c.cost_missing)}</span>
        </div>
      </div>
      <Card>
        <div className="space-y-4 p-4">
          <p className="max-w-4xl text-lg leading-snug">{c.sentence}</p>
          {!!c.amounts?.stolen && <Figures amounts={c.amounts} />}
        </div>
        {!!c.money_map.nodes.length && <div className="border-t border-line"><MoneyMap {...c.money_map} /></div>}
      </Card>
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Card title="What happened, step by step">{c.steps.length ? <Timeline found={c} reload={reload} /> : <Empty>Nothing yet.</Empty>}</Card>
        <div className="space-y-4">
          <Card title="Customer">
            <div className="space-y-3 p-4 text-sm">
              {c.customer ? (
                <>
                  <p><b className="font-semibold">{c.customer.name}</b> <span className="text-soft">{c.customer.id}</span></p>
                  {c.messages.map((m) => <blockquote key={m.id} className="border-l-2 border-line pl-3 whitespace-pre-wrap">{m.text}<footer className="text-xs text-soft">{m.from}, {clock(m.at)}</footer></blockquote>)}
                  {c.message_to_caller && <div><h3 className="text-xs font-semibold text-soft">Our message to the customer</h3><p className="whitespace-pre-wrap">{c.message_to_caller}</p></div>}
                  {c.report && <div><h3 className="text-xs font-semibold text-soft">Report to your bank</h3><p className="whitespace-pre-wrap">{c.report}</p></div>}
                </>
              ) : <p className="text-soft">A customer of {c.customer_bank}. Their name, messages and files are shown only to their own bank.</p>}
            </div>
          </Card>
          {!!c.links.length && (
            <Card title="Linked cases">
              <ul className="divide-y divide-line text-sm">{c.links.map((l, i) => (
                <li key={i} className="px-4 py-2.5">
                  {l.case_uid ? <Link to={`/cases/${encodeURIComponent(l.case_uid)}`} className="font-semibold text-brand hover:underline">{l.kind === 'UNFREEZE' ? 'Unfreeze request' : 'Case'} {l.city_case_id}</Link> : <span>A case at {l.customer_bank}</span>}
                  <p className="text-soft">{l.account_id ? `Money from both reached ${l.account_id}.` : 'Both are about the same theft or freeze.'}</p>
                </li>))}
              </ul>
            </Card>
          )}
          {!!c.freezes.length && (
            <Card title="Freezes">
              <ul className="divide-y divide-line text-sm">{c.freezes.map((f) => (
                <li key={f.freeze_id} className="flex justify-between gap-2 px-4 py-2.5"><span>{f.account_id}<br /><span className="text-soft">{f.kind.toLowerCase()}, {f.status.toLowerCase().replace('_', ' ')}{f.lapses_at && f.status === 'ACTIVE' && ` until ${clock(f.lapses_at)}`}</span></span><b className="font-semibold">{taka(f.amount)}</b></li>))}
              </ul>
            </Card>
          )}
          {!!c.accounts.length && (
            <Card title="Your accounts in this case">
              <ul className="divide-y divide-line text-sm">{c.accounts.map((a) => (
                <li key={a.account_id} className="px-4 py-2.5"><b className="font-semibold">{a.account_id}</b> {a.owner}<p className="text-soft">{a.type.toLowerCase()}, opened {a.opened}{a.balance !== null && `, balance ${taka(a.balance)}`}{a.sim_changed && `, SIM changed ${a.sim_changed.slice(0, 10)}`}</p></li>))}
              </ul>
            </Card>
          )}
          {!!c.evidence.length && (
            <Card title="Answers and files">
              <ul className="divide-y divide-line text-sm">{c.evidence.map((e) => (
                <li key={e.id} className="px-4 py-2.5"><code className="text-xs text-soft">{e.id}</code> <span className="text-soft">{(e.info ?? e.kind).replaceAll('_', ' ').toLowerCase()}, {clock(e.at)}</span>{e.text && <p className="mt-0.5 line-clamp-6 whitespace-pre-wrap">{e.text}</p>}</li>))}
              </ul>
            </Card>
          )}
        </div>
      </div>
    </div>
  )
}
