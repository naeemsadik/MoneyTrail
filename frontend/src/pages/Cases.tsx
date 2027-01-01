import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { usePoll } from '../api'
import type { CaseItem } from '../types'
import { Badge, Card, Empty, Loading, PageTitle, Problem, StatusBadge, clock, dollars, taka, td, th } from '../ui'

type Found = { cases: CaseItem[]; runs: { run_id: string; connection: string; city_now: string; ends_at: string }[] }
const FILTERS = { all: 'All', urgent: 'Urgent', unsure: 'Unsure', open: 'Open', closed: 'Closed' }
type Filter = keyof typeof FILTERS

const fits = (c: CaseItem, f: Filter) =>
  f === 'all' || (f === 'urgent' && c.urgent) || (f === 'unsure' && c.unsure) || (f === 'open' && c.status !== 'CLOSED') || (f === 'closed' && c.status === 'CLOSED')

export function Cases() {
  const { data, error } = usePoll<Found>('/bank/cases')
  const [filter, setFilter] = useState<Filter>('all')
  const go = useNavigate()
  const shown = data?.cases.filter((c) => fits(c, filter)) ?? []
  return (
    <>
      <PageTitle title="Cases">
        <p className="text-sm text-soft">
          {data?.runs.length ? data.runs.map((r) => `${r.run_id}: city time ${clock(r.city_now)}, ends ${clock(r.ends_at)}`).join(' · ') : 'No run is going on'}
        </p>
      </PageTitle>
      <Problem error={error} />
      <div role="group" aria-label="Filter" className="mb-3 flex gap-1.5">
        {(Object.keys(FILTERS) as Filter[]).map((f) => (
          <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}
            className={`rounded-md px-3 py-1.5 text-sm font-medium ${filter === f ? 'bg-ink text-white' : 'bg-white text-soft hover:text-ink'}`}>
            {FILTERS[f]} {data && <span className="opacity-70">{data.cases.filter((c) => fits(c, f)).length}</span>}
          </button>
        ))}
      </div>
      <Card>
        {!data ? <Loading /> : !shown.length ? <Empty>{data.cases.length ? 'No case fits this filter.' : 'No case concerns your bank yet. Cases appear here by themselves.'}</Empty> : (
          <table className="w-full">
            <thead className="border-b border-line"><tr><th className={th}>Case</th><th className={th}>What happened</th><th className={`${th} text-right`}>Disputed</th><th className={`${th} text-right`}>Frozen</th><th className={th}>Status</th><th className={`${th} text-right`}>AI cost</th></tr></thead>
            <tbody className="divide-y divide-line">
              {shown.map((c) => (
                <tr key={c.case_uid} onClick={() => go(`/cases/${encodeURIComponent(c.case_uid)}`)} className="cursor-pointer hover:bg-paper/70">
                  <td className={`${td} whitespace-nowrap`}>
                    <a href={`/cases/${encodeURIComponent(c.case_uid)}`} onClick={(e) => { e.preventDefault(); e.stopPropagation(); go(`/cases/${encodeURIComponent(c.case_uid)}`) }} className="font-semibold text-brand hover:underline">{c.city_case_id ?? 'New'}</a>
                    <div className="text-xs text-soft">{c.run_id}, {clock(c.opened_at)}</div>
                  </td>
                  <td className={td}>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {c.urgent && <Badge tone="lost">Urgent</Badge>}{c.unsure && <Badge tone="gold">Unsure</Badge>}
                      <span>{c.sentence}</span>
                    </div>
                    <div className="mt-0.5 text-xs text-soft">{c.is_own_customer ? 'Your customer' : `Customer of ${c.customer_bank}`}{c.next_lapse && c.status !== 'CLOSED' && `, a freeze ends at ${clock(c.next_lapse)}`}</div>
                  </td>
                  <td className={`${td} text-right whitespace-nowrap`}>{c.amounts?.stolen ? taka(c.amounts.stolen) : ''}</td>
                  <td className={`${td} text-right whitespace-nowrap text-safe`}>{c.amounts?.frozen ? taka(c.amounts.frozen) : ''}</td>
                  <td className={td}><StatusBadge status={c.status} outcome={c.outcome} /></td>
                  <td className={`${td} text-right whitespace-nowrap text-soft`}>{dollars(c.cost_usd, c.cost_missing)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  )
}
