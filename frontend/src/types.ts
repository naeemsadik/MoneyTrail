export type Me = { name: string; email: string; role: 'ADMIN' | 'OFFICER'; bank: string | null; bank_name: string | null; access: 'OPEN' | 'PENDING' | 'SUSPENDED' }

export type Amounts = { stolen: number; frozen: number; temporary: number; lost: number; returned: number; unseen: number; moving: number }

export type CaseItem = {
  case_uid: string; city_case_id: string | null; run_id: string; connection: string; run_status: string; kind: 'THEFT' | 'UNFREEZE'
  status: 'OPEN' | 'SECURED' | 'CLOSED'; outcome: string | null; opened_at: string | null; closed_at: string | null
  customer_bank: string; is_own_customer: boolean; amounts: Amounts | null; sentence: string; cost_usd: number; cost_missing: boolean; linked: number
  next_lapse: string | null; verdict: string | null; urgent: boolean; unsure: boolean
}

export type Reason = { text: string; evidence_ids: string[] }
export type Signal = { name: string; value: unknown; evidence: string[]; points_to: string }

export type Step = {
  id: number; at: string; real_at: string; type: string; bank: string | null; title: string; result: string | null; mine: boolean
  reason: string | null; documents: string[]; evidence: string[]; unknowns: string[]; rejected: string[]; missing: string[]
  rule: { doc_id: string; situation: string; quote: string; effect: string } | null; certainty: string | null; warning: string | null
  signals?: Record<string, Signal[]>; corrections_used?: number[]
  accounts?: { account_id: string; involvement: string; reasons: Reason[]; innocent: string }[]
  private?: { text: string | null; kind: string | null; reasons: Reason[]; contradictions: string[]; other_side: string | null }
}

export type Freeze = {
  freeze_id: string; account_id: string; bank: string; amount: number; kind: string; status: string; case_uid: string | null; own: boolean
  basis: string | null; lapses_at: string | null; run_id?: string; run_status?: string; city_case_id?: string | null; minutes_left?: number | null
}

export type MapNode = {
  key: string; kind: 'victim' | 'account' | 'cash' | 'unseen'; bank: string; bank_name: string; own: boolean; label: string
  amount: number; frozen: number; temporary: number
}
export type MapEdge = { from: string; to: string; amount: number; at: string; ref: string }

export type CaseDetail = CaseItem & {
  city_now: string | null; customer: { id: string; name: string } | null
  messages: { id: string; at: string; from: string; text: string }[]
  evidence: { id: string; kind: string; info: string | null; text: string | null; at: string }[]
  message_to_caller: string | null; report: string | null
  accounts: { account_id: string; type: string; opened: string; owner: string | null; balance: number | null; sim_changed: string | null }[]
  freezes: Freeze[]; money_map: { nodes: MapNode[]; edges: MapEdge[] }; steps: Step[]
  links: { account_id: string; case_uid: string | null; city_case_id: string | null; kind: string; status: string; customer_bank: string }[]
  corrections: { id: number; step_id: number; text: string; author: string; created_at: string }[]
}
