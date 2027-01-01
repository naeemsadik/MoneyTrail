// An officer says that a decision was wrong, and why. Later, similar cases at the same bank get to hear it.
import { useEffect, useRef, useState } from 'react'
import { api, type ApiError } from '../api'
import type { CaseDetail, Step } from '../types'
import { Button, Card, Field, clock, inputStyle } from '../ui'

/** The bank's own verdicts and decisions. Only these can be corrected: another bank's are theirs to judge. */
export const correctable = (c: CaseDetail) => c.steps.filter((s) => s.mine && (s.type === 'VERDICT' || s.type === 'DECISION'))

const named = (s: Step) => `${clock(s.at)} ${s.type === 'VERDICT' ? 'Verdict' : 'Decision'}: ${s.title}${s.result ? `, ${s.result}` : ''}`

export function CorrectionForm({ caseUid, steps, close, saved }: { caseUid: string; steps: Step[]; close: () => void; saved: (id: number) => void }) {
  const [step, setStep] = useState(([...steps].reverse().find((s) => s.type === 'VERDICT') ?? steps[steps.length - 1]).id)
  const [text, setText] = useState('')
  const [problem, setProblem] = useState('')
  const [busy, setBusy] = useState(false)
  async function send(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true); setProblem('')
    try {
      const made = await api<{ id: number }>(`/bank/cases/${encodeURIComponent(caseUid)}/corrections`, 'POST', { step_id: step, text })
      saved(made.id)
    } catch (error) { setProblem((error as ApiError).message); setBusy(false) }
  }
  return (
    <form onSubmit={send} className="reveal space-y-3">
      {steps.length > 1 && (
        <Field label="Which decision was wrong?">
          <select value={step} onChange={(e) => setStep(Number(e.target.value))} className={inputStyle}>
            {[...steps].reverse().map((s) => <option key={s.id} value={s.id}>{named(s)}</option>)}
          </select>
        </Field>
      )}
      <Field label="What was wrong, and what should happen in cases like this?">
        <textarea required minLength={5} maxLength={2000} autoFocus value={text} onChange={(e) => setText(e.target.value)} rows={4} className={inputStyle} />
      </Field>
      {problem && <p role="alert" className="text-sm text-lost">{problem}</p>}
      <div className="flex gap-2"><Button kind="main" disabled={busy}>{busy ? 'Saving' : 'Save correction'}</Button><Button type="button" onClick={close}>Cancel</Button></div>
    </form>
  )
}

export function CorrectCard({ found, reload, startOpen }: { found: CaseDetail; reload: () => void; startOpen: boolean }) {
  const steps = correctable(found)
  const [open, setOpen] = useState(startOpen)
  const [saved, setSaved] = useState<number | null>(null)
  const card = useRef<HTMLDivElement>(null)
  useEffect(() => { if (startOpen) card.current?.scrollIntoView({ block: 'center' }) }, [startOpen])   // on a phone the card is below the map
  return (
    <div ref={card}>
      <Card title="Correct this case">
        <div className="space-y-3 p-4 text-sm">
          {!steps.length ? <p className="text-soft">Your bank has made no decision in this case, so there is nothing to correct here.</p>
            : open ? <CorrectionForm caseUid={found.case_uid} steps={steps} close={() => setOpen(false)} saved={(id) => { setSaved(id); setOpen(false); reload() }} />
            : (
              <>
                <p className="text-soft">Was something decided wrongly? Say why, also after the case is closed. Later, similar cases at your bank take it into account.</p>
                <Button kind="main" onClick={() => { setOpen(true); setSaved(null) }}>Write a correction</Button>
              </>
            )}
          {saved && <p role="status" className="reveal rounded-md bg-safe/10 px-3 py-2 font-medium text-safe">Saved as correction #{saved}.</p>}
          {!!found.corrections.length && (
            <ul className="space-y-2 border-t border-line pt-3">{found.corrections.map((c) => (
              <li key={c.id}><b className="font-semibold">#{c.id}</b> {c.text}<p className="text-xs text-soft">{c.author}</p></li>))}
            </ul>
          )}
        </div>
      </Card>
    </div>
  )
}
