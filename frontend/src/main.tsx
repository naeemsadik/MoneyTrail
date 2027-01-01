import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { api } from './api'
import './index.css'
import { AdminActivity, AdminBanks, AdminCost, AdminFailures, AdminPrivate } from './pages/Admin'
import { Corrections, Documents, Freezes, Messages, Notices } from './pages/BankPages'
import { Case } from './pages/Case'
import { Cases } from './pages/Cases'
import { Live } from './pages/Live'
import { SignIn } from './pages/SignIn'
import type { Me } from './types'
import { Button, Mark } from './ui'

const BANK: [string, string, React.ReactNode][] = [
  ['/', 'Cases', <Cases />], ['/freezes', 'Freezes', <Freezes />], ['/messages', 'Questions', <Messages />],
  ['/notices', 'Notices', <Notices />], ['/documents', 'Documents', <Documents />], ['/corrections', 'Corrections', <Corrections />],
]
const ADMIN: [string, string, React.ReactNode][] = [
  ['/', 'Activity', <AdminActivity />], ['/live', 'Live city', <Live />], ['/banks', 'Banks', <AdminBanks />], ['/failures', 'Failures', <AdminFailures />], ['/cost', 'AI cost', <AdminCost />],
  ['/private-logs', 'Private logs', <AdminPrivate />],
]

function Waiting({ me }: { me: Me }) {
  const suspended = me.access === 'SUSPENDED'
  return (
    <div className="mx-auto max-w-lg py-24 text-center">
      <h1 className="text-2xl font-semibold">{suspended ? 'Your bank’s access is suspended' : 'Waiting for approval'}</h1>
      <p className="mt-3 text-soft">{suspended ? 'The service goes on protecting your customers. Please contact the Golden Hour team to open the portal again.' : `The Golden Hour team checks every new officer of ${me.bank_name}. This page opens by itself once you are approved.`}</p>
    </div>
  )
}

function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined)
  const { pathname } = useLocation()
  // Asked again and again, so an approval or a suspension shows without a new sign-in.
  useEffect(() => {
    const check = () => api<Me>('/auth/me').then(setMe).catch((e) => e.status === 401 && setMe(null))
    check()
    const timer = setInterval(check, 4000)
    return () => clearInterval(timer)
  }, [])
  if (me === undefined) return null
  if (me === null) return <SignIn onDone={setMe} />
  if (me.role === 'ADMIN' && pathname.replace(/\/$/, '') === '/live') return <Live />   // the office display has no menu
  const pages = me.role === 'ADMIN' ? ADMIN : BANK
  return (
    <>
      <header className="top-0 z-20 border-b border-line bg-white sm:sticky">
        <div className="mx-auto flex max-w-[1320px] flex-wrap items-center gap-x-6 px-5">
          <span className="flex items-center gap-2 py-3 font-semibold"><Mark />Golden Hour</span>
          {me.access === 'OPEN' && <nav className="flex gap-1 overflow-x-auto max-sm:order-last max-sm:w-full">{pages.map(([path, name]) => (
            <NavLink key={path} to={path} end={path === '/'} className={({ isActive }) => `border-b-2 px-2.5 py-3 text-sm font-medium whitespace-nowrap ${isActive ? 'border-brand text-ink' : 'border-transparent text-soft hover:text-ink'}`}>{name}</NavLink>))}</nav>}
          <div className="ml-auto flex items-center gap-3 text-sm"><span>{me.bank_name ?? 'Service admin'} <span className="text-soft">{me.role === 'OFFICER' && me.name}</span></span>
            <Button onClick={() => api('/auth/logout', 'POST', {}).finally(() => setMe(null))}>Sign out</Button></div>
        </div>
      </header>
      <main className="mx-auto max-w-[1320px] px-5 py-6">
        {me.access !== 'OPEN' ? <Waiting me={me} /> : (
          <Routes>
            {pages.map(([path, , page]) => <Route key={path} path={path} element={page} />)}
            {me.role === 'OFFICER' && <Route path="/cases/:id" element={<Case />} />}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        )}
      </main>
    </>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><BrowserRouter><App /></BrowserRouter></StrictMode>)
