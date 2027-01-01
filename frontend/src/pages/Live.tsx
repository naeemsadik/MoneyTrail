// The live city: on top of the admin's first page, and alone at /live for a screen that stays open.
import { Component, lazy, Suspense, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { usePoll, type ApiError } from '../api'
import { placeName, toEvents, useConcerns, type CityEvent, type Concern } from '../cityEvents'
import type { Bank, Overview } from '../types'
import { clock, dollars, type Tone } from '../ui'

const BankCity = lazy(() => import('../components/BankCity'))
const DOTS: Record<Tone, string> = { safe: 'bg-[#4cc38a]', lost: 'bg-[#f0736a]', gold: 'bg-[#f2b84b]', brand: 'bg-[#4fc4cb]', plain: 'bg-white/50' }
const quiet = 'rounded-md border border-white/20 px-2.5 py-1 text-xs font-medium text-white/85 hover:bg-white/10'

/** If the 3D part cannot load or draw, the page goes on without it. */
class Safe extends Component<{ fallback: ReactNode; children: ReactNode }, { broken: boolean }> {
  state = { broken: false }
  static getDerivedStateFromError() { return { broken: true } }
  render() { return this.state.broken ? this.props.fallback : this.props.children }
}

// Each computer remembers its own choice. In the light view the 3D code is not even downloaded.
const VIEW = 'golden-hour-view'
function useLight() {
  const [light, setLight] = useState(() => { try { return localStorage.getItem(VIEW) === 'light' } catch { return false } })
  const change = (next: boolean) => {
    setLight(next)
    try { localStorage.setItem(VIEW, next ? 'light' : '3d') } catch { /* private window: remembered until the page closes */ }
  }
  return [light, change] as const
}

type LightProps = { banks: Bank[]; connected: string[]; concerns: Concern[]; events: CityEvent[]; failed?: boolean }

/** The same facts as the 3D city, as plain cards: no drawing and no movement. */
function LightView({ banks, connected, concerns, events, failed }: LightProps) {
  return (
    <div className="absolute inset-0 overflow-y-auto px-4 pt-24 pb-4 text-sm">
      {failed && <p className="mb-3 text-white/70">This computer cannot show the 3D city, so this is the light view.</p>}
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{banks.map((b) => {
        const open = concerns.filter((c) => c.bank === b.bank).length, on = connected.includes(b.bank)
        const last = events.findLast((e) => e.bank === b.bank || e.from === b.bank || e.to === b.bank)
        return (
          <li key={b.bank} className={`rounded-lg border px-4 py-3 ${open ? 'border-[#f0736a]/60' : 'border-white/12'} ${on ? 'bg-white/10' : 'bg-white/4'}`}>
            <div className="flex items-baseline justify-between gap-2"><b className="font-semibold">{b.name}</b><span className={`text-xs ${on ? 'text-[#9fe0e3]' : 'text-white/60'}`}>{on ? 'Connected' : 'Not connected'}</span></div>
            <p className="mt-1 text-white/70">{b.cases} cases{open > 0 && <span className="text-[#ffb3ac]"> · {open} to note</span>}</p>
            <p className="mt-2 flex items-baseline gap-2 text-xs text-white/80">{last ? <><span className={`size-2 shrink-0 rounded-full ${DOTS[last.tone]}`} /><span className="min-w-0 break-words"><b className="font-semibold text-white">{last.word}</b> {last.text}, {clock(last.at)}</span></> : 'Nothing has happened here yet.'}</p>
          </li>)
      })}</ul>
    </div>
  )
}

function Concerns({ concerns, note }: { concerns: Concern[]; note: (keys: string[]) => void }) {
  return (
    <section aria-label="Concerns" className="flex min-h-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center justify-between gap-2 px-4">
        <h2 className="text-sm font-semibold">Concerns <span className="font-normal text-white/60">{concerns.length || ''}</span></h2>
        {concerns.length > 1 && <button className={quiet} onClick={() => note(concerns.map((c) => c.key))}>Note all</button>}
      </header>
      {!concerns.length ? <p className="px-4 pb-4 text-sm text-white/60">Nothing needs attention. New concerns stay here until you mark them as noted.</p> : (
        <ul className="min-h-0 flex-1 divide-y divide-white/10 overflow-y-auto border-t border-white/10">{concerns.map((c) => (
          <li key={c.key} className="flex items-start gap-3 px-4 py-2.5 text-sm">
            <div className="min-w-0 flex-1">
              <p><b className="font-semibold text-[#ffb3ac]">{c.word}</b> <span className="text-white/60">{placeName(c.bank)}, {clock(c.at)}</span></p>
              <p className="break-words text-white/90">{c.text}</p>
              <p className="text-xs text-white/50">{c.where}</p>
            </div>
            <button className={quiet} onClick={() => note([c.key])} aria-label={`Noted: ${c.word}, ${c.text}`}>Noted</button>
          </li>))}
        </ul>)}
    </section>
  )
}

function Latest({ events }: { events: CityEvent[] }) {
  return (
    <section aria-label="Latest events" className="shrink-0 border-t border-white/10 px-4 py-3">
      <h2 className="mb-2 text-sm font-semibold">Latest events</h2>
      {!events.length ? <p className="text-sm text-white/60">Nothing has happened yet.</p> : (
        <ul className="space-y-1.5 text-xs">{events.slice(-5).reverse().map((e) => (
          <li key={e.id} className="grid grid-cols-[2.4rem_1fr] gap-2"><time className="text-white/50">{clock(e.at)}</time><span className="truncate text-white/80" title={e.text}><b className="font-semibold text-white">{e.word}</b> {e.text}</span></li>))}
        </ul>)}
    </section>
  )
}

export function CityView({ data, error, full = false }: { data: Overview | null; error?: ApiError | null; full?: boolean }) {
  const { data: found } = usePoll<{ banks: Bank[] }>('/admin/banks')
  const [light, setLight] = useLight()
  const [now, setNow] = useState<CityEvent | null>(null)
  const show = useCallback((event: CityEvent) => setNow(event), [])
  const events = useMemo(() => (data ? toEvents(data.activity) : null), [data])
  const { concerns, note } = useConcerns(data?.activity)
  const running = data?.runs.filter((r) => r.status === 'RUNNING') ?? []
  const connected = [...new Set(running.flatMap((r) => r.banks ?? []))]
  const banks = found?.banks ?? []
  useEffect(() => {
    const timer = setTimeout(() => setNow(null), 7000)
    return () => clearTimeout(timer)
  }, [now])
  const cards = { banks, connected, concerns, events: events ?? [] }
  const list = <LightView {...cards} failed />
  return (
    <div className={`grid overflow-hidden bg-ink text-white [color-scheme:dark] ${full ? 'min-h-dvh lg:h-dvh lg:grid-cols-[minmax(0,1fr)_360px]' : 'rounded-lg lg:h-[540px] lg:grid-cols-[minmax(0,1fr)_320px]'}`}>
      <div className={`relative min-h-[420px] min-w-0 ${full ? 'h-[62dvh] lg:h-auto' : ''}`}>
        {light ? <LightView {...cards} /> : <Safe fallback={list}><Suspense fallback={null}><BankCity banks={banks} connected={connected} concerns={concerns} events={events} onShow={show} fallback={list} /></Suspense></Safe>}
        <div className={`pointer-events-none absolute inset-x-0 top-0 z-10 flex flex-wrap items-start justify-between gap-3 p-4${light ? ' bg-ink' : ''}`}>
          <div>
            <p className="font-semibold">{full ? 'Golden Hour live' : 'Live city'}</p>
            <p className="text-sm text-white/70">{!data ? 'Loading' : !running.length ? 'No run is going on' : running.map((r) => `${r.run_id}: city time ${clock(r.city_now)}, ${r.closed} of ${r.cases} cases closed, AI cost ${dollars(r.cost_usd)}`).join(' · ')}</p>
            {error && <p role="alert" className="mt-1 text-sm text-[#ffb3ac]">Not updating. {error.message}</p>}
          </div>
          <div className="pointer-events-auto flex gap-2"><button className={quiet} onClick={() => { setLight(!light); setNow(null) }} title={light ? undefined : 'Easier on a slow or busy computer'}>{light ? '3D view' : 'Light view'}</button>{full ? (
            <><button className={quiet} onClick={() => (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen()).catch(() => null)}>Full screen</button><Link to="/" className={quiet}>Back to admin</Link></>
          ) : <Link to="/live" className={quiet}>Open office display</Link>}</div>
        </div>
        <div className="pointer-events-none absolute inset-x-0 bottom-0 flex flex-wrap items-end justify-between gap-3 p-4">
          <p className={`flex max-w-xl items-baseline gap-2 rounded-md bg-ink/85 px-3 py-2 text-sm transition-opacity duration-700 ${now ? '' : 'opacity-0'}`}>
            {now && <><span className={`size-2 shrink-0 rounded-full ${DOTS[now.tone]}`} /><span><b className="font-semibold">{now.word}</b> <span className="text-white/85">{now.text}</span></span></>}
          </p>
        </div>
      </div>
      <aside className="flex max-h-[560px] min-h-0 flex-col border-t border-white/10 bg-black/15 lg:max-h-none lg:border-t-0 lg:border-l">
        <Concerns concerns={concerns} note={note} />
        <Latest events={events ?? []} />
      </aside>
    </div>
  )
}

export function Live() {
  const { data, error } = usePoll<Overview>('/admin/overview')
  return <main><h1 className="sr-only">Live city</h1><CityView data={data} error={error} full /></main>
}
