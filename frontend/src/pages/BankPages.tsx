// The smaller pages of the bank portal: freezes, answered messages, notices, documents, corrections.
import { DocumentText } from '../components/DocumentText'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, usePoll, type ApiError } from '../api'
import type { CaseItem, Freeze } from '../types'
import { Badge, Button, Card, Empty, Field, Loading, PageTitle, Problem, StatusBadge, buttonStyle, clock, day, dollars, inputStyle, taka, td, th, type Tone } from '../ui'

const LIVE = ['ACTIVE', 'STARTING', 'UNDER_REVIEW']

function freezeLook(f: Freeze): [string, Tone] {
  if (f.status === 'RELEASED') return ['Released', 'plain']
  if (f.status === 'LAPSED') return ['Ended by itself', 'lost']
  if (f.status === 'UNDER_REVIEW') return ['Under review', 'gold']
  return f.kind === 'PERMANENT' ? ['Frozen for good', 'safe'] : ['Frozen for now', 'gold']
}

export function Freezes() {
  const { data, error } = usePoll<{ freezes: Freeze[] }>('/bank/freezes')
  return (
    <>
      <PageTitle title="Freezes at your bank" />
      <Problem error={error} />
      <Card>
        {!data ? <Loading /> : !data.freezes.length ? <Empty>No money is frozen at your bank.</Empty> : (
          <table className="w-full">
            <thead className="border-b border-line"><tr><th className={th}>Account</th><th className={`${th} text-right`}>Amount</th><th className={th}>Status</th><th className={th}>Time left</th><th className={th}>Document</th><th className={th}>Case</th></tr></thead>
            <tbody className="divide-y divide-line">{data.freezes.map((f) => {
              const [word, tone] = freezeLook(f)
              return (
                <tr key={f.freeze_id + f.run_id}>
                  <td className={`${td} font-semibold`}>{f.account_id}<div className="text-xs font-normal text-soft">{f.freeze_id}</div></td>
                  <td className={`${td} text-right`}>{taka(f.amount)}</td>
                  <td className={td}><Badge tone={tone}>{word}</Badge></td>
                  <td className={td}>{f.minutes_left != null && LIVE.includes(f.status) ? `${Math.max(0, f.minutes_left).toFixed(0)} city minutes` : ''}</td>
                  <td className={`${td} text-soft`}>{f.basis}</td>
                  <td className={td}>{f.case_uid ? <Link className="text-brand hover:underline" to={`/cases/${encodeURIComponent(f.case_uid)}`}>{f.run_id} {f.city_case_id}</Link> : <span className="text-soft">From an earlier shift</span>}</td>
                </tr>
              )
            })}</tbody>
          </table>
        )}
      </Card>
    </>
  )
}

type Answered = { id: string; run_id: string; from: string; text: string; reply: string | null; at: string; replied_at: string | null; sources: string[]; why: string | null; cost_usd: number }

export function Messages() {
  const { data, error } = usePoll<{ messages: Answered[] }>('/bank/messages')
  return (
    <>
      <PageTitle title="Questions answered" />
      <Problem error={error} />
      <Card>
        {!data ? <Loading /> : !data.messages.length ? <Empty>No customer of yours has asked a question yet.</Empty> : (
          <ul className="divide-y divide-line text-sm">{data.messages.map((m) => (
            <li key={m.run_id + m.id + m.at} className="grid gap-4 px-4 py-3 md:grid-cols-2">
              <div><p className="whitespace-pre-wrap">{m.text}</p><p className="mt-1 text-xs text-soft">{m.from}, {m.run_id}, {clock(m.at)}</p></div>
              <div>{m.reply ? <p className="whitespace-pre-wrap">{m.reply}</p> : <p className="text-soft">Being answered</p>}<p className="mt-1 text-xs text-soft">{m.replied_at && `Sent ${clock(m.replied_at)}. `}{m.sources.length > 0 && `From ${m.sources.join(', ')}. `}{m.why} AI cost {dollars(m.cost_usd)}</p></div>
            </li>))}
          </ul>
        )}
      </Card>
    </>
  )
}

type Notice = { id: number; title: string; body: string; author: string; updated_at: string }

export function Notices() {
  const { data, error, reload } = usePoll<{ notices: Notice[] }>('/bank/notices', 5000)
  const blank = { id: 0, title: '', body: '' }
  const [form, setForm] = useState(blank)
  const [problem, setProblem] = useState('')
  async function save(event: React.FormEvent) {
    event.preventDefault()
    try {
      await api(form.id ? `/bank/notices/${form.id}` : '/bank/notices', form.id ? 'PUT' : 'POST', { title: form.title, body: form.body })
      setForm(blank); setProblem(''); reload()
    } catch (e) { setProblem((e as ApiError).message) }
  }
  async function remove(id: number) {
    try { await api(`/bank/notices/${id}`, 'DELETE'); if (form.id === id) setForm(blank); reload() } catch (e) { setProblem((e as ApiError).message) }
  }
  return (
    <>
      <PageTitle title="Notices" />
      <Problem error={error} />
      <div className="grid items-start gap-4 lg:grid-cols-[1fr_380px]">
        <Card>
          {!data ? <Loading /> : !data.notices.length ? <Empty>No notices. Add one, and the next answer to a customer will use it.</Empty> : (
            <ul className="divide-y divide-line">{data.notices.map((n) => (
              <li key={n.id} className="flex items-start justify-between gap-4 px-4 py-3">
                <div className="text-sm"><h3 className="font-semibold">{n.title}</h3><p className="whitespace-pre-wrap">{n.body}</p><p className="mt-1 text-xs text-soft">{n.author}, {day(n.updated_at)}</p></div>
                <div className="flex shrink-0 gap-2"><Button onClick={() => setForm(n)}>Replace</Button><Button kind="danger" onClick={() => remove(n.id)}>Remove</Button></div>
              </li>))}
            </ul>
          )}
        </Card>
        <Card title={form.id ? 'Replace this notice' : 'Add a notice'}>
          <form onSubmit={save} className="space-y-3 p-4">
            <Field label="Title"><input required minLength={2} maxLength={160} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} className={inputStyle} /></Field>
            <Field label="Text"><textarea required minLength={2} maxLength={4000} rows={5} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} className={inputStyle} /></Field>
            {problem && <p role="alert" className="text-sm text-lost">{problem}</p>}
            <div className="flex gap-2"><Button kind="main">{form.id ? 'Replace' : 'Add notice'}</Button>{!!form.id && <Button type="button" onClick={() => setForm(blank)}>Cancel</Button>}</div>
            <p className="text-xs text-soft">Notices help to answer customers’ questions. They can never allow a freeze.</p>
          </form>
        </Card>
      </div>
    </>
  )
}

type Doc = { has_force: boolean; in_use: boolean; id: string; issuer: string; title: string; issued: string; effective: string; replaces: string | null; format: string; text: string; rules: { purpose: string; situation: string; effect: string; requires: string[]; requires_any: string[]; quote: string }[] }

export function Documents() {
  const { data, error } = usePoll<{ documents: Doc[] }>('/bank/documents', 60000)
  const [open, setOpen] = useState<string | null>(null)
  const listed = [...(data?.documents ?? [])].sort((a, b) => Number(b.in_use && !!b.rules.length) - Number(a.in_use && !!a.rules.length))   // those we act on come first
  const doc = listed.find((d) => d.id === open) ?? listed[0]
  return (
    <>
      <PageTitle title="Bank documents"><p className="text-sm text-soft">Read only. The city provides these, and only they can allow a freeze.</p></PageTitle>
      <Problem error={error} />
      {!data ? <Card><Loading /></Card> : !data.documents.length ? <Card><Empty>The library has not been prepared yet.</Empty></Card> : (
        <div className="grid items-start gap-4 lg:grid-cols-[320px_1fr]">
          <Card><ul className="max-h-[75vh] divide-y divide-line overflow-y-auto text-sm">{listed.map((d) => (
            <li key={d.id}><button onClick={() => setOpen(d.id)} className={`w-full px-4 py-2.5 text-left hover:bg-paper ${d.id === doc?.id ? 'bg-paper' : ''}`}>
              <span className="font-medium">{d.title}</span>{d.in_use && !!d.rules.length && <> <Badge tone="brand">Freeze rule</Badge></>}{!d.has_force ? <> <Badge tone="lost">No force</Badge></> : !d.in_use && <> <Badge tone="plain">Not in use</Badge></>}<br /><span className="text-xs text-soft">{d.id}, {d.issuer}, from {d.effective}</span></button></li>))}
          </ul></Card>
          {doc && (
            <Card title={doc.title} side={<span className="text-xs text-soft">{doc.format}{doc.replaces && `, replaces ${doc.replaces}`}</span>}>
              {!doc.has_force && <p className="border-b border-line p-4 text-sm">Only the five banks and the City Banking Office can make rules. We never act on this document.</p>}
              {doc.has_force && !doc.in_use && <p className="border-b border-line p-4 text-sm">A newer document has replaced this one, or it is not in force yet. We do not act on it.</p>}
              {!!doc.rules.length && (
                <div className="space-y-2 border-b border-line p-4 text-sm">{doc.rules.map((r, i) => (
                  <div key={i}><b className="font-semibold">{r.purpose}</b>: {r.situation} <span className="text-soft">{r.effect !== 'UNKNOWN' && `${r.effect.toLowerCase()}. `}Needs {[...r.requires, r.requires_any.join(' or ')].filter(Boolean).join(', ').replaceAll('_', ' ').toLowerCase() || 'nothing more'}.</span></div>))}
                </div>
              )}
              <div className="max-h-[65vh] overflow-auto p-4"><DocumentText text={doc.text} /></div>
            </Card>
          )}
        </div>
      )}
    </>
  )
}

type Correction = { id: number; case_uid: string; case_kind: string; text: string; author: string; created_at: string; city_case_id: string | null; run_id: string; used_in: { case_uid: string; name: string }[] }

export function Corrections() {
  const { data, error } = usePoll<{ corrections: Correction[] }>('/bank/corrections', 5000)
  const { data: all } = usePoll<{ cases: CaseItem[] }>('/bank/cases', 5000)
  const [words, setWords] = useState('')
  const finished = (all?.cases ?? []).filter((c) => c.status === 'CLOSED' && c.is_own_customer && `${c.city_case_id} ${c.run_id} ${c.sentence}`.toLowerCase().includes(words.trim().toLowerCase()))
  const corrected = new Set(data?.corrections.map((c) => c.case_uid))
  return (
    <>
      <PageTitle title="Officer corrections"><p className="text-sm text-soft">Later, similar cases at your bank take these into account. They make us more careful, and can never cause a freeze.</p></PageTitle>
      <Problem error={error} />
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <Card title="Finished cases you can correct" side={!!finished.length && <span className="text-xs text-soft">{finished.length > 12 ? `newest 12 of ${finished.length}` : finished.length}</span>}>
          <div className="border-b border-line p-3"><input type="search" aria-label="Find a finished case" placeholder="Case, run or amount" value={words} onChange={(e) => setWords(e.target.value)} className={inputStyle} /></div>
          {!all ? <Loading /> : !finished.length ? <Empty>{words ? 'No finished case fits.' : 'No case of your customers is finished yet.'}</Empty> : (
            <ul className="divide-y divide-line text-sm">{finished.slice(0, 12).map((c) => (
              <li key={c.case_uid} className="flex items-center gap-3 px-4 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-1.5"><b className="font-semibold">{c.city_case_id ?? 'Case'}</b><StatusBadge status={c.status} outcome={c.outcome} />{corrected.has(c.case_uid) && <Badge tone="gold">Corrected</Badge>}<span className="text-xs text-soft">{c.run_id}, {clock(c.opened_at)}</span></p>
                  <p className="mt-0.5 text-soft">{c.sentence}</p>
                </div>
                <Link to={`/cases/${encodeURIComponent(c.case_uid)}?correct`} className={buttonStyle()}>Correct</Link>
              </li>))}
            </ul>
          )}
        </Card>
        <Card title="Corrections by your bank" side={!!data?.corrections.length && <span className="text-xs text-soft">{data.corrections.length}</span>}>
          {!data ? <Loading /> : !data.corrections.length ? <Empty>None yet. Choose a finished case, or “Mark as wrong” at any verdict or decision in a case.</Empty> : (
            <ul className="divide-y divide-line text-sm">{data.corrections.map((c) => (
              <li key={c.id} className="px-4 py-3"><p><b className="font-semibold">#{c.id}</b> {c.text}</p>
                <p className="mt-1 text-xs text-soft">{c.author}, {day(c.created_at)}, about <Link className="text-brand hover:underline" to={`/cases/${encodeURIComponent(c.case_uid)}`}>{c.run_id} {c.city_case_id}</Link> ({c.case_kind.replaceAll('_', ' ')})</p>
                <p className="mt-1">{c.used_in.length ? <span className="flex flex-wrap gap-x-3"><span>Used in {c.used_in.length} later {c.used_in.length === 1 ? 'case' : 'cases'}:</span>{c.used_in.slice(0, 6).map((u) => <Link key={u.case_uid} className="whitespace-nowrap text-brand hover:underline" to={`/cases/${encodeURIComponent(u.case_uid)}`}>{u.name}</Link>)}{c.used_in.length > 6 && <span className="text-soft">and {c.used_in.length - 6} more</span>}</span> : <span className="text-soft">Not used yet</span>}</p>
              </li>))}
            </ul>
          )}
        </Card>
      </div>
    </>
  )
}
