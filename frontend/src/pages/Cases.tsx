import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { usePoll } from '../api'
import type { CaseItem } from '../types'
import { Badge, Card, Choice, Empty, Loading, PageTitle, Problem, StatusBadge, clock, dollars, inputStyle, taka, td, th } from '../ui'

type Found = { cases: CaseItem[]; runs: { run_id: string; connection: string; city_now: string; ends_at: string }[] }
const FILTERS = { all: 'All', urgent: 'Urgent', unsure: 'Unsure', linked: 'Linked', open: 'Open', closed: 'Closed' }
type Filter = keyof typeof FILTERS

const fits = (c: CaseItem, f: Filter) =>
  f === 'all' || (f === 'urgent' && c.urgent) || (f === 'unsure' && c.unsure) || (f === 'linked' && c.linked > 0) || (f === 'open' && c.status !== 'CLOSED') || (f === 'closed' && c.status === 'CLOSED')

/** Typing finds a case by its number, its run, or any word or amount in its sentence. */
const holds = (c: CaseItem, words: string) => `${c.city_case_id} ${c.run_id} ${c.sentence}`.toLowerCase().includes(words.trim().toLowerCase())

export function Cases() {
  const { data, error } = usePoll<Found>('/bank/cases')
  const [filter, setFilter] = useState<Filter>('all')
  const [words, setWords] = useState('')
  const go = useNavigate()
  const shown = data?.cases.filter((c) => fits(c, filter) && holds(c, words)) ?? []
  return (
    <>
      <PageTitle title="Cases">
        <p className="text-sm text-soft">
          {data?.runs.length ? data.runs.map((r) => `${r.run_id}: city time ${clock(r.city_now)}, ends ${clock(r.ends_at)}`).join(' · ') : 'No run is going on'}
        </p>
      </PageTitle>
      <Problem error={error} />
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <Choice label="Filter" value={filter} onChange={setFilter} options={(Object.keys(FILTERS) as Filter[]).map((f) => [f,
          <>{FILTERS[f]} {data && <span className="font-normal text-soft">{data.cases.filter((c) => fits(c, f)).length}</span>}</>])} />
        <div className="w-full sm:w-64"><input type="search" aria-label="Find a case" placeholder="Case, run or amount" value={words} onChange={(e) => setWords(e.target.value)} className={inputStyle} /></div>
      </div>
      <Card>
        {!data ? <Loading /> : !shown.length ? <Empty>{data.cases.length ? 'No case fits. Try another filter or fewer words.' : 'No case concerns your bank yet. Cases appear here by themselves.'}</Empty> : (
          <div className="overflow-x-auto"><table className="w-full">
            <thead className="border-b border-line"><tr><th className={th}>Case</th><th className={th}>What happened</th><th className={`${th} text-right max-sm:hidden`}>Disputed</th><th className={`${th} text-right max-sm:hidden`}>Frozen</th><th className={th}>Status</th><th className={`${th} text-right max-sm:hidden`}>AI cost</th></tr></thead>
            <tbody className="divide-y divide-line">
              {shown.map((c) => (
                <tr key={c.case_uid} onClick={() => go(`/cases/${encodeURIComponent(c.case_uid)}`)} className="cursor-pointer hover:bg-paper/70">
                  <td className={`${td} whitespace-nowrap`}>
                    <a href={`/cases/${encodeURIComponent(c.case_uid)}`} onClick={(e) => { e.preventDefault(); e.stopPropagation(); go(`/cases/${encodeURIComponent(c.case_uid)}`) }} className="font-semibold text-brand hover:underline">{c.city_case_id ?? 'New'}</a>
                    <div className="text-xs text-soft">{c.run_id}, {clock(c.opened_at)}</div>
                  </td>
                  <td className={td}>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {c.urgent && <Badge tone="lost">Urgent</Badge>}{c.unsure && <Badge tone="gold">Unsure</Badge>}{c.linked > 0 && <Badge tone="brand">{c.linked === 1 ? 'Linked case' : `${c.linked} linked cases`}</Badge>}
                      <span>{c.sentence}</span>
                    </div>
                    <div className="mt-0.5 text-xs text-soft">{c.is_own_customer ? 'Your customer' : `Customer of ${c.customer_bank}`}{c.next_lapse && c.status !== 'CLOSED' && `, a freeze ends at ${clock(c.next_lapse)}`}</div>
                  </td>
                  <td className={`${td} text-right whitespace-nowrap max-sm:hidden`}>{c.amounts?.stolen ? taka(c.amounts.stolen) : ''}</td>
                  <td className={`${td} text-right whitespace-nowrap max-sm:hidden text-safe`}>{c.amounts?.frozen ? taka(c.amounts.frozen) : ''}</td>
                  <td className={td}><StatusBadge status={c.status} outcome={c.outcome} /></td>
                  <td className={`${td} text-right whitespace-nowrap max-sm:hidden text-soft`}>{dollars(c.cost_usd, c.cost_missing)}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Card>
    </>
  )
}
