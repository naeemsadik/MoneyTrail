// Small shared pieces. Colour always comes with a word, so nothing depends on colour alone.
import type { ReactNode } from 'react'
import type { ApiError } from './api'

export const taka = (amount: number) => `${amount.toLocaleString('en-US')} Tk`

export const dollars = (amount: number | null, missing = false) =>
  amount === null ? 'price missing' : `$${amount.toFixed(4)}${missing ? ' + price missing' : ''}`

/** City time is Dhaka time, whatever the officer's computer says. */
export const clock = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Dhaka' }) : ''

export const day = (iso: string) =>
  new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Dhaka' })

const TONES = {
  safe: 'bg-safe/10 text-safe', lost: 'bg-lost/10 text-lost', gold: 'bg-gold/12 text-gold',
  brand: 'bg-brand/10 text-brand', plain: 'bg-ink/6 text-soft',
}
export type Tone = keyof typeof TONES

export function Badge({ tone = 'plain', children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return <span title={title} className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold whitespace-nowrap ${TONES[tone]}`}>{children}</span>
}

const OUTCOMES: Record<string, [string, Tone]> = {
  RECOVERED: ['All money safe', 'safe'], PARTIAL: ['Part of it safe', 'gold'], LOST: ['Money lost', 'lost'],
  REJECTED: ['Not acted on', 'plain'], DUPLICATE: ['Duplicate', 'plain'], RELEASED: ['Released', 'safe'], RELEASE_REFUSED: ['Freeze stays', 'gold'],
}

export function StatusBadge({ status, outcome }: { status: string; outcome: string | null }) {
  if (status === 'CLOSED') {
    const [word, tone] = OUTCOMES[outcome ?? ''] ?? ['Run ended first', 'lost']
    return <Badge tone={tone}>{word}</Badge>
  }
  return status === 'SECURED' ? <Badge tone="safe">Secured, watching</Badge> : <Badge tone="brand">Working</Badge>
}

export function Card({ title, side, children, className = '' }: { title?: ReactNode; side?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`overflow-x-auto rounded-xl border border-line bg-white shadow-xs ${className}`}>
      {title && (
        <header className="flex items-center justify-between gap-3 border-b border-line px-4 py-3">
          <h2 className="text-sm font-semibold">{title}</h2>
          {side}
        </header>
      )}
      {children}
    </section>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="px-4 py-10 text-center text-sm text-soft">{children}</p>
}

export function Problem({ error }: { error: ApiError | null }) {
  return error ? <p role="alert" className="mb-3 rounded-lg border border-lost/25 bg-lost/5 px-4 py-2.5 text-sm text-lost">{error.message}</p> : null
}

export function Loading() {
  return (
    <div role="status" aria-label="Loading" className="space-y-2 p-4">
      {[90, 70, 80].map((width) => <div key={width} className="h-4 animate-pulse rounded bg-ink/8 motion-reduce:animate-none" style={{ width: `${width}%` }} />)}
    </div>
  )
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      {children}
    </div>
  )
}

type Look = 'plain' | 'main' | 'danger' | 'small'

/** How a button looks. Links that act like a button use it too. */
export const buttonStyle = (kind: Look = 'plain') => {
  const look = {
    plain: 'border border-line bg-white hover:border-soft/40 hover:bg-paper', main: 'bg-brand text-white shadow-xs hover:bg-brand/90',
    danger: 'border border-lost/30 bg-white text-lost hover:bg-lost/5', small: 'border border-line bg-white text-soft hover:border-soft/40 hover:text-ink',
  }[kind]
  return `press inline-flex shrink-0 items-center justify-center rounded-md font-medium whitespace-nowrap disabled:opacity-50 ${kind === 'small' ? 'px-2 py-1 text-xs' : 'px-3.5 py-2 text-sm'} ${look}`
}

export function Button({ children, kind, ...rest }: { kind?: Look } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button {...rest} className={buttonStyle(kind)}>{children}</button>
}

/** One choice out of a few. It switches at once: people use it all day. */
export function Choice<T extends string>({ label, options, value, onChange }: { label: string; options: [T, ReactNode][]; value: T; onChange: (value: T) => void }) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap gap-0.5 rounded-lg bg-ink/6 p-0.5">
      {options.map(([key, name]) => (
        <button key={key} type="button" onClick={() => onChange(key)} aria-pressed={value === key}
          className={`rounded-md px-3 py-1.5 text-sm font-medium whitespace-nowrap ${value === key ? 'bg-white text-ink shadow-sm' : 'text-soft hover:text-ink'}`}>{name}</button>))}
    </div>
  )
}

export const inputStyle = 'w-full rounded-md border border-line bg-white px-3 py-2 text-sm transition-colors placeholder:text-soft/70 hover:border-soft/50'

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="block text-sm font-medium"><span className="mb-1.5 block">{label}</span>{children}</label>
}

export const th = 'bg-paper/70 px-4 py-2.5 text-left text-xs font-semibold text-soft'
export const td = 'px-4 py-2.5 align-top text-sm'

/** The clock of the tab icon. */
export const Mark = () => (
  <svg viewBox="0 0 32 32" className="size-6" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#0f2a3d" /><rect x="1" y="1" width="30" height="30" rx="7" fill="none" stroke="#fff" strokeOpacity="0.3" strokeWidth="2" /><path d="M16 7v9l6 4" stroke="#f2b84b" strokeWidth="3" fill="none" strokeLinecap="round" /></svg>
)
