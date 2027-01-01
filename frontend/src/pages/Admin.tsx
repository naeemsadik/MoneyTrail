// The admin panel, for the service's own team. It shows no customer names, messages or reasons.
import { useCallback, useEffect, useState } from 'react'
import { api, usePoll, type ApiError } from '../api'
import { Badge, Button, Card, Empty, Loading, PageTitle, Problem, StatusBadge, clock, day, dollars, td, th, type Tone } from '../ui'

type Officer = { id: number; name: string; email: string; status: string; created_at: string }
type Bank = { bank: string; name: string; status: string; cases: number; freezes: number; notices: number; officers: Officer[] }
const STATUS: Record<string, [string, Tone]> = { APPROVED: ['Approved', 'safe'], PENDING: ['Waiting for approval', 'gold'], SUSPENDED: ['Suspended', 'lost'], NONE: ['Not signed up', 'plain'] }

export function AdminBanks() {
  const { data, error, reload } = usePoll<{ banks: Bank[] }>('/admin/banks')
  const act = async (path: string) => { await api(path, 'POST', {}).catch(() => null); reload() }
  return (
    <>
      <PageTitle title="Banks"><p className="text-sm text-soft">Suspending a bank closes its portal. The AI goes on with its cases.</p></PageTitle>
      <Problem error={error} />
      <Card>{!data ? <Loading /> : (
        <ul className="divide-y divide-line">{data.banks.map((b) => {
          const [word, tone] = STATUS[b.status]
          return (
            <li key={b.bank} className="px-4 py-3">
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="font-semibold">{b.name}</h2><Badge tone={tone}>{word}</Badge>
                <span className="text-sm text-soft">{b.cases} cases, {b.freezes} freezes, {b.notices} notices</span>
                <span className="ml-auto">{b.status === 'APPROVED' ? <Button kind="danger" onClick={() => act(`/admin/banks/${b.bank}/suspend`)}>Suspend</Button>
                  : b.status === 'SUSPENDED' ? <Button kind="main" onClick={() => act(`/admin/banks/${b.bank}/approve`)}>Approve again</Button> : null}</span>
              </div>
              {b.officers.map((o) => (
                <div key={o.id} className="mt-2 flex flex-wrap items-center gap-3 text-sm">
                  <span>{o.name} <span className="text-soft">{o.email}, signed up {day(o.created_at)}</span></span>
                  {o.status === 'PENDING' ? <><Badge tone="gold">Waiting</Badge><Button kind="main" onClick={() => act(`/admin/officers/${o.id}/approve`)}>Approve</Button><Button kind="danger" onClick={() => act(`/admin/officers/${o.id}/reject`)}>Reject</Button></> : <Badge tone="safe">Approved</Badge>}
                </div>))}
            </li>
          )
        })}</ul>)}
      </Card>
    </>
  )
}

type Overview = {
  runs: { run_uid: string; run_id: string; connection: string; status: string; starts_at: string | null; ends_at: string | null; created_at: string; seconds_per_minute: number | null; messages: number; cases: number; closed: number; waiting_events: number; banks: string[] | null; cost_usd: number; city_now: string | null }[]
  activity: { id: number; city_at: string; type: string; bank: string | null; title: string; result: string | null; city_case_id: string | null; run_id: string; customer_bank: string }[]
  failures: { id: number; source: string; code: string; message: string; settled: string | null; at: string; run_id: string | null; city_case_id: string | null }[]
  refusals: { id: number; type: string; target: string; error: string; basis: string | null; city_at: string; run_id: string; city_case_id: string | null }[]
  cost: {
    total: { usd: number; calls: number; failed: number; price_missing: number; input_tokens: number; cached_tokens: number; output_tokens: number }
    purposes: { purpose: string; model: string; calls: number; failed: number; usd: number | null; avg_ms: number }[]
    cases: { case_uid: string; city_case_id: string | null; kind: string; outcome: string | null; status: string; bank: string; run_id: string; calls: number; usd: number | null }[]
    outside: { library: number; questions: number }
  }
}
const useOverview = () => usePoll<Overview>('/admin/overview')

export function AdminActivity() {
  const { data, error } = useOverview()
  return (
    <>
      <PageTitle title="Activity" />
      <Problem error={error} />
      {!data ? <Card><Loading /></Card> : (
        <div className="space-y-4">
          <Card title="Runs">{!data.runs.length ? <Empty>No run yet. Start one in the Test Runner.</Empty> : (
            <table className="w-full"><thead className="border-b border-line"><tr>{['Run', 'Status', 'City time', 'Banks connected', 'Messages', 'Cases closed', 'AI cost'].map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead>
              <tbody className="divide-y divide-line">{data.runs.slice(0, 12).map((r) => (
                <tr key={r.run_uid}><td className={`${td} font-semibold`}>{r.run_id}<div className="text-xs font-normal text-soft">{r.connection}, {day(r.created_at)}</div></td>
                  <td className={td}><Badge tone={r.status === 'RUNNING' ? 'brand' : 'plain'}>{r.status.toLowerCase()}</Badge></td>
                  <td className={td}>{r.city_now ? `${clock(r.city_now)} of ${clock(r.ends_at)}` : r.ends_at && `${clock(r.starts_at)} to ${clock(r.ends_at)}`}</td>
                  <td className={td}>{r.banks?.join(', ')}</td><td className={td}>{r.messages}</td><td className={td}>{r.closed} of {r.cases}</td><td className={td}>{dollars(r.cost_usd)}</td></tr>))}
              </tbody></table>)}
          </Card>
          <Card title="Latest steps, across all banks">{!data.activity.length ? <Empty>Nothing has happened yet.</Empty> : (
            <ul className="divide-y divide-line text-sm">{data.activity.map((a) => (
              <li key={a.id} className="grid grid-cols-[3rem_7rem_5rem_1fr] gap-3 px-4 py-2"><time className="text-soft">{clock(a.city_at)}</time><span className="text-soft">{a.run_id} {a.city_case_id}</span><span>{a.bank ?? a.customer_bank}</span><span>{a.title}{a.result && <span className="text-soft"> · {a.result}</span>}</span></li>))}
            </ul>)}
          </Card>
        </div>)}
    </>
  )
}

export function AdminFailures() {
  const { data, error } = useOverview()
  return (
    <>
      <PageTitle title="What failed" />
      <Problem error={error} />
      {!data ? <Card><Loading /></Card> : (
        <div className="space-y-4">
          <Card title="Failures, and how each ended">{!data.failures.length ? <Empty>Nothing has failed.</Empty> : (
            <table className="w-full"><thead className="border-b border-line"><tr>{['When', 'Where', 'What', 'How it ended'].map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead>
              <tbody className="divide-y divide-line">{data.failures.map((f) => (
                <tr key={f.id}><td className={`${td} whitespace-nowrap text-soft`}>{day(f.at)}</td><td className={`${td} whitespace-nowrap`}>{f.run_id ?? 'service'} {f.city_case_id}</td>
                  <td className={td}><Badge tone="lost">{f.code.replaceAll('_', ' ').toLowerCase()}</Badge> {f.message}</td><td className={td}>{f.settled ?? <span className="text-soft">Open</span>}</td></tr>))}
              </tbody></table>)}
          </Card>
          <Card title="Requests that a bank refused">{!data.refusals.length ? <Empty>No bank has refused a request.</Empty> : (
            <table className="w-full"><thead className="border-b border-line"><tr>{['City time', 'Case', 'Request', 'Reason', 'Document'].map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead>
              <tbody className="divide-y divide-line">{data.refusals.map((r) => (
                <tr key={r.id}><td className={`${td} text-soft`}>{clock(r.city_at)}</td><td className={td}>{r.run_id} {r.city_case_id}</td><td className={td}>{r.type.replaceAll('_', ' ').toLowerCase()} {r.target}</td><td className={td}>{(r.error ?? '').replaceAll('_', ' ').toLowerCase()}</td><td className={`${td} text-soft`}>{r.basis}</td></tr>))}
              </tbody></table>)}
          </Card>
        </div>)}
    </>
  )
}

export function AdminCost() {
  const { data, error } = useOverview()
  const cost = data?.cost
  return (
    <>
      <PageTitle title="AI cost" />
      <Problem error={error} />
      {!cost ? <Card><Loading /></Card> : (
        <div className="space-y-4">
          <Card><dl className="flex flex-wrap gap-x-10 gap-y-3 p-4">{([
            ['In total', dollars(cost.total.usd, cost.total.price_missing > 0)], ['Calls', `${cost.total.calls}`], ['Failed calls', `${cost.total.failed}`],
            ['Tokens in', cost.total.input_tokens.toLocaleString()], ['of them cached', cost.total.cached_tokens.toLocaleString()], ['Tokens out', cost.total.output_tokens.toLocaleString()],
            ['Reading bank documents', dollars(cost.outside.library)], ['Questions without a case', dollars(cost.outside.questions)],
          ] as [string, string][]).map(([name, value]) => <div key={name}><dt className="text-xs text-soft">{name}</dt><dd className="text-lg font-semibold">{value}</dd></div>)}</dl></Card>
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <Card title="By purpose">{!cost.purposes.length ? <Empty>No calls yet.</Empty> : (
              <table className="w-full"><thead className="border-b border-line"><tr>{['Purpose', 'Model', 'Calls', 'Average time', 'Cost'].map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead>
                <tbody className="divide-y divide-line">{cost.purposes.map((p) => <tr key={p.purpose + p.model}><td className={td}>{p.purpose}</td><td className={`${td} text-soft`}>{p.model}</td><td className={td}>{p.calls}{!!p.failed && `, ${p.failed} failed`}</td><td className={td}>{(p.avg_ms / 1000).toFixed(1)} s</td><td className={td}>{dollars(p.usd)}</td></tr>)}</tbody></table>)}
            </Card>
            <Card title="By case">{!cost.cases.length ? <Empty>No cases yet.</Empty> : (
              <table className="w-full"><thead className="border-b border-line"><tr>{['Case', 'Customer’s bank', 'Status', 'Calls', 'Cost'].map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead>
                <tbody className="divide-y divide-line">{cost.cases.map((c) => <tr key={c.case_uid}><td className={`${td} font-medium`}>{c.run_id} {c.city_case_id}</td><td className={td}>{c.bank}</td><td className={td}><StatusBadge status={c.status} outcome={c.outcome} /></td><td className={td}>{c.calls}</td><td className={td}>{dollars(c.usd)}</td></tr>)}</tbody></table>)}
            </Card>
          </div>
        </div>)}
    </>
  )
}

type Place = { name: string; what: string; lines: number; phones: number; codes: number; keys: number; found_in: string[] }
type Search = { places: Place[]; tokens: { in_use: number; left_over: number }; clean: boolean }

const Count = ({ n }: { n: number }) => <span className={n ? 'font-semibold text-lost' : 'text-safe'}>{n.toLocaleString('en-US')}</span>

/** Searches the service's own log and database for private data. It starts on opening the page, and again on the button. */
export function AdminPrivate() {
  const [found, setFound] = useState<Search | null>(null)
  const [at, setAt] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const search = useCallback(() => {
    setBusy(true); setError(null)
    api<Search>('/admin/private-data').then((r) => { setFound(r); setAt(new Date().toISOString()) }).catch(setError).finally(() => setBusy(false))
  }, [])
  useEffect(search, [search])
  return (
    <>
      <PageTitle title="Private logs"><Button kind="main" onClick={search} disabled={busy}>{busy ? 'Searching' : 'Search again'}</Button></PageTitle>
      <p className="mb-4 max-w-3xl text-sm text-soft">Phone numbers, one-time codes, bank tokens and our own keys must never be written down. This searches every line and every row for them, and shows only how many it found, never the text.</p>
      <Problem error={error} />
      <Card title={!found ? 'Searching' : found.clean ? <Badge tone="safe">Nothing private found</Badge> : <Badge tone="lost">Something was found</Badge>} side={at && <span className="text-xs text-soft">Searched {day(at)}, city time</span>}>
        {!found ? <Loading /> : (
          <div className="overflow-x-auto"><table className="w-full"><thead className="border-b border-line"><tr>{['Where', 'Searched', 'Phone numbers', 'Tokens and codes', 'Our keys and passwords', 'Found in'].map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead>
            <tbody className="divide-y divide-line">{found.places.map((p) => (
              <tr key={p.name}><td className={`${td} font-semibold`}>{p.name}</td><td className={`${td} text-soft`}>{p.lines.toLocaleString('en-US')} {p.what}</td>
                <td className={td}><Count n={p.phones} /></td><td className={td}><Count n={p.codes} /></td><td className={td}><Count n={p.keys} /></td>
                <td className={`${td} text-soft`}>{p.found_in.length ? `table ${p.found_in.join(', ')}` : ''}</td></tr>))}
              <tr><td className={`${td} font-semibold`}>Bank tokens</td><td className={`${td} text-soft`} colSpan={5}>{found.tokens.in_use} in use by runs that are going on. <Count n={found.tokens.left_over} /> left over from runs that have ended.</td></tr>
            </tbody></table></div>)}
      </Card>
      <p className="mt-3 max-w-3xl text-xs text-soft">Before each search it must find planted examples, so a zero means that it looked. The logs of the web server and of the database are outside this page: <code>scripts/check_private_logs.sh</code> searches those as well.</p>
    </>
  )
}
