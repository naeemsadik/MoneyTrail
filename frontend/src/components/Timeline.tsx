// The timeline of a case: what was done, how it ended, and behind each decision its reasons.
import { useState } from 'react'
import { api, type ApiError } from '../api'
import type { CaseDetail, Reason, Signal, Step } from '../types'
import { Badge, Button, clock, inputStyle, type Tone } from '../ui'

const NAMES: Record<string, [string, Tone]> = {
  MESSAGE: ['Message', 'brand'], CALLER_UPDATE: ['Message', 'brand'], TRACE: ['Trace', 'plain'], TRANSFER_FOUND: ['Trace', 'plain'], TRANSFER_SEEN: ['Money moved', 'gold'],
  VERDICT: ['Verdict', 'brand'], DECISION: ['Decision', 'brand'], ACTION: ['Action', 'plain'], RESULT: ['Result', 'safe'],
  ACTION_FAILED: ['Failed', 'lost'], ACTION_UNCERTAIN: ['No answer', 'lost'], ACTION_SETTLED: ['Settled', 'safe'], FREEZE_LAPSED: ['Freeze ended', 'lost'],
  RULE_CHANGE: ['Rule change', 'gold'], LINK: ['Linked', 'plain'], LLM_DOWN: ['Model down', 'lost'], RUN_ENDED: ['Run ended', 'lost'],
}
const WORDS: Record<string, string> = {
  holds_stolen_money: 'Holds stolen money', unsure_with_signs: 'Not sure, but there are signs', unsure: 'Not sure', ordinary_recipient: 'Ordinary recipient',
}
const SIGNALS: Record<string, string> = {
  account_age_days: 'Age of the account in days', usual_month_in_taka: 'Money in, usual month and tonight', separate_reporters: 'People who reported money that came here',
  sent_on_within_minutes_percent: 'Sent on within minutes, %', cashed_out_since_taka: 'Cash taken out since, Tk', different_payers: 'Different payers',
  sim_changed: 'SIM changed', earlier_dealings: 'Earlier payments between the two', owners_usual_payment_taka: 'The owner’s usual payment', freezes_on_the_account: 'Freezes on the account',
}

const show = (value: unknown): string =>
  value !== null && typeof value === 'object'
    ? Object.entries(value).filter(([, v]) => !Array.isArray(v) || v.length).map(([k, v]) => `${k.replaceAll('_', ' ')} ${Array.isArray(v) ? v.join(', ') : typeof v === 'number' ? v.toLocaleString('en-US') : v}`).join(', ')
    : typeof value === 'number' ? value.toLocaleString('en-US') : String(value)

function Ids({ ids }: { ids: string[] }) {
  return <>{ids.map((id) => <code key={id} className="mr-1 inline-block rounded bg-ink/6 px-1 text-xs">{id}</code>)}</>
}

function Reasons({ items }: { items: Reason[] }) {
  return <ul className="space-y-1.5">{items.map((r) => <li key={r.text}>{r.text} <Ids ids={r.evidence_ids} /></li>)}</ul>
}

function Part({ name, children }: { name: string; children: React.ReactNode }) {
  return <div><h4 className="mb-1 text-xs font-semibold text-soft">{name}</h4>{children}</div>
}

function SignalList({ account, signals }: { account: string; signals: Signal[] }) {
  return (
    <Part name={`What the records of ${account} say`}>
      <ul className="space-y-1">
        {signals.map((s) => (
          <li key={s.name + show(s.value)} className="flex flex-wrap items-baseline gap-x-2">
            <span>{SIGNALS[s.name] ?? s.name}: <b className="font-semibold">{show(s.value)}</b></span>
            <span className={s.points_to === 'theft' ? 'text-lost' : 'text-safe'}>{s.points_to === 'theft' ? 'points to theft' : 'speaks for the owner'}</span>
          </li>
        ))}
      </ul>
    </Part>
  )
}

function Details({ step }: { step: Step }) {
  const p = step.private
  return (
    <div className="mt-2 space-y-3 rounded-md border border-line bg-paper/60 p-3 text-sm">
      {step.warning && <p className="font-medium text-lost">{step.warning}</p>}
      {p?.text && <Part name="In the customer’s words"><p className="whitespace-pre-wrap">{p.text}</p></Part>}
      {!!p?.reasons.length && <Part name="Why"><Reasons items={p.reasons} /></Part>}
      {p?.other_side && <Part name="The best argument against it"><p>{p.other_side}</p></Part>}
      {!!p?.contradictions.length && <Part name="What does not fit together"><ul className="list-disc pl-4">{p.contradictions.map((c) => <li key={c}>{c}</li>)}</ul></Part>}
      {step.accounts?.map((a) => (
        <Part key={a.account_id} name={`${a.account_id}: ${WORDS[a.involvement] ?? a.involvement}`}>
          <Reasons items={a.reasons} />
          <p className="mt-1 text-soft">Innocent explanation we considered: {a.innocent}</p>
        </Part>
      ))}
      {Object.entries(step.signals ?? {}).map(([account, signals]) => <SignalList key={account} account={account} signals={signals} />)}
      {step.rule && (
        <Part name={`Bank document ${step.rule.doc_id}`}>
          <blockquote className="border-l-2 border-brand/40 pl-2">{step.rule.quote}</blockquote>
          <p className="mt-1 text-soft">{step.rule.situation}</p>
        </Part>
      )}
      {!step.rule && !!step.documents.length && <Part name="Documents"><Ids ids={step.documents} /></Part>}
      {!!step.evidence.length && <Part name="Evidence"><Ids ids={step.evidence} /></Part>}
      {!!step.missing.length && <Part name="Still missing"><p>{step.missing.join(', ').replaceAll('_', ' ').toLowerCase()}</p></Part>}
      {!!step.rejected.length && <Part name="What we did not do, and why"><ul className="list-disc pl-4">{step.rejected.map((r) => <li key={r}>{r}</li>)}</ul></Part>}
      {!!step.unknowns.length && <Part name="What we do not know"><ul className="list-disc pl-4">{step.unknowns.map((u) => <li key={u}>{u}</li>)}</ul></Part>}
    </div>
  )
}

function MarkWrong({ caseUid, step, done }: { caseUid: string; step: Step; done: () => void }) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [problem, setProblem] = useState('')
  async function send(event: React.FormEvent) {
    event.preventDefault()
    try {
      await api(`/bank/cases/${encodeURIComponent(caseUid)}/corrections`, 'POST', { step_id: step.id, text })
      setOpen(false); setText(''); setProblem(''); done()
    } catch (error) { setProblem((error as ApiError).message) }
  }
  if (!open) return <button onClick={() => setOpen(true)} className="text-xs font-medium text-soft underline underline-offset-2 hover:text-ink">Mark as wrong</button>
  return (
    <form onSubmit={send} className="mt-2 space-y-2">
      <textarea required minLength={5} autoFocus value={text} onChange={(e) => setText(e.target.value)} rows={2} className={inputStyle}
        placeholder="What was wrong, and what should happen in cases like this?" />
      {problem && <p className="text-sm text-lost">{problem}</p>}
      <div className="flex gap-2"><Button kind="main">Save correction</Button><Button type="button" onClick={() => setOpen(false)}>Cancel</Button></div>
    </form>
  )
}

const hasDetails = (s: Step) =>
  !!(s.warning || s.private || s.rule || s.evidence.length || s.documents.length || s.unknowns.length || s.rejected.length || s.missing.length || s.accounts?.length || Object.keys(s.signals ?? {}).length)

export function Timeline({ found, reload }: { found: CaseDetail; reload: () => void }) {
  const [open, setOpen] = useState<Set<number>>(new Set())
  const toggle = (id: number) => setOpen((old) => { const next = new Set(old); next.has(id) ? next.delete(id) : next.add(id); return next })
  return (
    <ol className="divide-y divide-line">
      {found.steps.some((s) => !s.mine && s.bank) && <li className="px-4 py-2 text-xs text-soft">Steps marked “at” another bank are shown without their reasons. Only that bank sees them.</li>}
      {found.steps.map((step) => {
        const [name, tone] = NAMES[step.type] ?? [step.type, 'plain' as Tone]
        const details = hasDetails(step), isOpen = open.has(step.id)
        const corrections = found.corrections.filter((c) => c.step_id === step.id)
        return (
          <li key={step.id} className="grid grid-cols-[3rem_6.5rem_1fr] gap-x-3 px-4 py-2.5 text-sm">
            <time className="pt-px text-soft">{clock(step.at)}</time>
            <span><Badge tone={step.result?.startsWith('refused') ? 'lost' : tone}>{name}</Badge></span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <p className="font-medium">{step.title}{step.result && <span className="font-normal text-soft"> · {step.result}</span>}
                  {!step.mine && step.bank && <span className="font-normal text-soft"> · at {step.bank}</span>}</p>
                {details && <button onClick={() => toggle(step.id)} aria-expanded={isOpen} className="text-xs font-semibold text-brand hover:underline">{isOpen ? 'Hide reasons' : 'Show reasons'}</button>}
              </div>
              {step.reason && <p className="text-soft">{step.reason}</p>}
              {step.corrections_used?.map((n) => <p key={n} className="mt-1 text-brand">Used officer correction #{n} from an earlier, similar case.</p>)}
              {isOpen && <Details step={step} />}
              {corrections.map((c) => <p key={c.id} className="mt-1.5 rounded bg-gold/10 px-2 py-1">Correction #{c.id} by {c.author}: {c.text}</p>)}
              {(step.type === 'VERDICT' || step.type === 'DECISION') && step.mine && <MarkWrong caseUid={found.case_uid} step={step} done={reload} />}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
