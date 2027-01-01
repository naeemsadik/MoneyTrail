import { useState } from 'react'
import { api, type ApiError } from '../api'
import type { Me } from '../types'
import { Button, Field, Mark, inputStyle } from '../ui'

const BANKS = { BCB: 'Byte City Bank', DOEL: 'Doel Wallet', NEON: 'Neon Bank', OHB: 'Old Harbour Bank', SKY: 'Skyline Bank' }

export function SignIn({ onDone }: { onDone: (me: Me) => void }) {
  const [signingUp, setSigningUp] = useState(false)
  const [form, setForm] = useState({ email: '', password: '', name: '', bank: 'BCB' })
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [key]: e.target.value })

  async function send(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true); setMessage('')
    try {
      if (signingUp) await api('/auth/signup', 'POST', form)
      onDone(await api<Me>('/auth/login', 'POST', { email: form.email, password: form.password }))
    } catch (error) {
      setMessage((error as ApiError).message)
    } finally { setBusy(false) }
  }

  return (
    <main className="grid min-h-dvh md:grid-cols-2">
      <div className="flex flex-col justify-center bg-ink px-8 py-12 text-white lg:px-16">
        <p className="flex items-center gap-2 text-lg font-semibold"><Mark />Golden Hour</p>
        <h1 className="mt-6 max-w-lg text-4xl leading-tight font-semibold tracking-tight">Stop stolen money before it becomes cash.</h1>
        <p className="mt-4 max-w-md text-white/75">One service for the five banks of Byte City. It follows stolen money from bank to bank, asks the right bank to freeze it, and writes down every reason.</p>
      </div>
      <div className="flex items-center justify-center px-6 py-12">
      <form onSubmit={send} className="w-full max-w-md space-y-4 rounded-xl border border-line bg-white p-7 shadow-xs">
        <h2 className="text-lg font-semibold">{signingUp ? 'Sign up as a fraud officer' : 'Sign in'}</h2>
        {signingUp && (
          <>
            <Field label="Your name"><input required minLength={2} value={form.name} onChange={set('name')} className={inputStyle} autoComplete="name" /></Field>
            <Field label="Your bank">
              <select value={form.bank} onChange={set('bank')} className={inputStyle}>{Object.entries(BANKS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
            </Field>
          </>
        )}
        <Field label="Email"><input required type="email" value={form.email} onChange={set('email')} className={inputStyle} autoComplete="username" /></Field>
        <Field label={signingUp ? 'Password, at least 8 characters' : 'Password'}>
          <input required type="password" minLength={signingUp ? 8 : 1} value={form.password} onChange={set('password')} className={inputStyle} autoComplete={signingUp ? 'new-password' : 'current-password'} />
        </Field>
        {message && <p role="alert" className="text-sm text-lost">{message}</p>}
        <div className="flex items-center justify-between">
          <Button kind="main" disabled={busy}>{signingUp ? 'Sign up' : 'Sign in'}</Button>
          <button type="button" onClick={() => { setSigningUp(!signingUp); setMessage('') }} className="text-sm text-brand hover:underline">
            {signingUp ? 'I already have an account' : 'Sign up for your bank'}
          </button>
        </div>
      </form>
      </div>
    </main>
  )
}
