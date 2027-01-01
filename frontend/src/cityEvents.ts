// Turns the steps of all cases into what the live city shows: money on its way, AI checks, and concerns.
import { useCallback, useEffect, useState } from 'react'
import type { Activity } from './types'
import type { Tone } from './ui'

export const BANKS: Record<string, string> = { BCB: 'Byte City Bank', DOEL: 'Doel Wallet', NEON: 'Neon Bank', OHB: 'Old Harbour Bank', SKY: 'Skyline Bank' }
export const placeName = (id: string) => (id === 'CASH' ? 'Cash' : BANKS[id] ?? id)

export type CityEvent = { id: number; at: string; kind: 'money' | 'check' | 'action'; bank: string; tone: Tone; word: string; text: string; from?: string; to?: string; amount?: string }
export type Concern = { key: string; id: number; at: string; bank: string; word: string; text: string; where: string }

/** An office screen has passers-by, so an account keeps only its bank and its last two digits. */
export const masked = (text: string) => text.replace(/\b(BC|DW|NB|OH|SK)-\d*(\d\d)\b/g, '$1-••$2')

const CHECKS: Record<string, string> = { TRACE: 'AI trace', TRANSFER_FOUND: 'AI trace', VERDICT: 'AI verdict', DECISION: 'AI decision', LINK: 'Cases linked', RULE_CHANGE: 'Rule change', LLM_DOWN: 'AI check failed' }
const ACTIONS: Record<string, [string, Tone]> = {
  MESSAGE: ['Message', 'brand'], CALLER_UPDATE: ['Message', 'brand'], ACTION: ['Request', 'brand'], RESULT: ['Answer', 'safe'], ACTION_SETTLED: ['Settled', 'safe'],
  ACTION_FAILED: ['Failed', 'lost'], ACTION_UNCERTAIN: ['No answer', 'gold'], FREEZE_LAPSED: ['Freeze ended', 'lost'], RUN_ENDED: ['Run ended', 'lost'],
}
const THEFT = ['We think this was a theft', 'The money does not look honest']

const refused = (a: Activity) => !!a.result?.startsWith('refused')
const bankOf = (a: Activity) => a.bank ?? a.customer_bank
const words = (a: Activity) => masked(a.title + (a.result && !a.title.endsWith(a.result) ? ` · ${a.result}` : ''))

/** "12,000 Tk left NB-123" with "to OHB", "from OHB" or "in cash" becomes a journey between two places. */
function journey(a: Activity) {
  const said = a.title.match(/^([\d,]+) Tk (left|arrived at) /)
  const other = a.result === 'in cash' ? 'CASH' : a.result?.match(/^(?:to|from) (\w+)$/)?.[1]
  if (!said || !a.bank || !other || !(other in BANKS || other === 'CASH')) return null
  return { amount: `${said[1]} Tk`, ...(said[2] === 'left' ? { from: a.bank, to: other } : { from: other, to: a.bank }) }
}

function toEvent(a: Activity): CityEvent {
  const base = { id: a.id, at: a.city_at, bank: bankOf(a) }
  if (a.type === 'TRANSFER_SEEN') {
    const trip = journey(a)
    if (!trip) return { ...base, kind: 'action', tone: 'gold', word: 'Money moved', text: words(a) }
    const toCash = trip.to === 'CASH'
    const route = trip.from === trip.to ? `inside ${placeName(trip.to)}` : `${placeName(trip.from)} to ${placeName(trip.to)}`
    return { ...base, ...trip, kind: 'money', tone: toCash ? 'lost' : 'gold', word: toCash ? 'Cash taken' : 'Money moved', text: `${trip.amount}, ${route}` }
  }
  if (a.type in CHECKS) return { ...base, kind: 'check', tone: THEFT.includes(a.title) || a.type === 'LLM_DOWN' ? 'lost' : 'brand', word: CHECKS[a.type], text: words(a) }
  const [word, tone] = refused(a) ? ['Refused', 'lost' as Tone] : ACTIONS[a.type] ?? ['Step', 'plain' as Tone]
  return { ...base, kind: 'action', tone, word, text: words(a) }
}

/** Oldest first. Two cases, or both ends of a payment, may report the same transfer: it travels once. */
export function toEvents(activity: Activity[]): CityEvent[] {
  const trips = new Set<string>()
  return [...activity].sort((a, b) => a.id - b.id).flatMap((a) => {
    const event = toEvent(a)
    if (event.kind === 'money') {
      const trip = [a.run_id, event.at, event.text].join('|')
      if (trips.has(trip)) return []
      trips.add(trip)
    }
    return [event]
  })
}

function concernWord(a: Activity): string | null {
  if (a.type === 'VERDICT') return THEFT.includes(a.title) ? 'Theft' : null
  if (a.type === 'TRANSFER_SEEN') return journey(a)?.to === 'CASH' ? 'Cash taken' : null
  if (refused(a)) return 'Refused'
  return { FREEZE_LAPSED: 'Freeze ended', ACTION_FAILED: 'Failed', ACTION_UNCERTAIN: 'No answer', LLM_DOWN: 'AI check failed', RUN_ENDED: 'Not closed' }[a.type] ?? null
}

// Concerns outlive the 80 steps the service sends, and a change of page. Only the keys of noted ones go to the disk.
const STORE = 'golden-hour-noted'
const known = new Map<string, Concern>()
const noted = new Set<string>((() => { try { return JSON.parse(localStorage.getItem(STORE) ?? '[]') as string[] } catch { return [] } })())
const waiting = () => [...known.values()].filter((c) => !noted.has(c.key)).sort((a, b) => b.id - a.id)

export function useConcerns(activity: Activity[] | undefined) {
  const [concerns, setConcerns] = useState<Concern[]>(waiting)
  useEffect(() => {
    for (const a of activity ?? []) {
      const word = concernWord(a), key = `${a.run_id}:${a.id}`
      if (word && !known.has(key)) known.set(key, { key, id: a.id, at: a.city_at, bank: bankOf(a), word, text: words(a), where: [a.run_id, a.city_case_id].filter(Boolean).join(' ') })
    }
    setConcerns(waiting())
  }, [activity])
  const note = useCallback((keys: string[]) => {
    keys.forEach((key) => noted.add(key))
    try { localStorage.setItem(STORE, JSON.stringify([...noted].slice(-1000))) } catch { /* private window: remembered until the page closes */ }
    setConcerns(waiting())
  }, [])
  return { concerns, note }
}
