import { Database, Gauge, Palette, SlidersHorizontal, UserRound } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { formatUsd, fullName, limitUsedPercent, parseDollars, passwordProblem } from '../account'
import { applyAppearance, cleanAppearance } from '../appearance'
import { useAuth, useUser } from '../authContext'
import { errorMessage } from '../errors'
import { relativeTime } from '../format'
import type { Usage } from '../types'
import { cx } from './classes'
import ConfirmDialog from './ConfirmDialog'
import Modal from './Modal'
import { PasswordField, TextField } from './fields'
import { Alert, Button, Skeleton } from './ui'
import AppearanceSettings from './AppearanceSettings'
import EffortPicker from './EffortPicker'
import { Switch } from '@/components/kit/switch'

export type SettingsTab = 'general' | 'appearance' | 'account' | 'data' | 'usage'

const TABS: { id: SettingsTab; label: string; icon: ReactNode }[] = [
  { id: 'general', label: 'General', icon: <SlidersHorizontal aria-hidden className="h-4 w-4" /> },
  { id: 'appearance', label: 'Appearance', icon: <Palette aria-hidden className="h-4 w-4" /> },
  { id: 'account', label: 'Account', icon: <UserRound aria-hidden className="h-4 w-4" /> },
  { id: 'data', label: 'Data controls', icon: <Database aria-hidden className="h-4 w-4" /> },
  { id: 'usage', label: 'Usage', icon: <Gauge aria-hidden className="h-4 w-4" /> },
]


export default function SettingsDialog({
  initialTab,
  onClose,
}: {
  initialTab: SettingsTab
  onClose: () => void
}) {
  const [tab, setTab] = useState<SettingsTab>(initialTab)
  return (
    <Modal title="Settings" onClose={onClose} bare className="max-w-3xl">
      <div className="flex h-[32rem] max-h-[calc(100vh-4rem)] flex-col sm:flex-row">
        <nav
          aria-label="Settings sections"
          className="flex shrink-0 gap-1 overflow-x-auto border-b border-slate-200 p-2 sm:w-52 sm:flex-col sm:border-b-0 sm:border-r"
        >
          <p className="hidden px-2.5 pb-2 pt-1 text-lg font-semibold sm:block">Settings</p>
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-current={tab === item.id ? 'page' : undefined}
              onClick={() => setTab(item.id)}
              className={cx(
                'flex h-9 shrink-0 items-center gap-2.5 rounded-md px-2.5 text-sm font-semibold',
                tab === item.id
                  ? 'bg-slate-100 text-slate-900'
                  : 'text-slate-700 hover:bg-slate-50 hover:text-slate-900',
              )}
            >
              <span className="text-slate-600">{item.icon}</span>
              {item.label}
            </button>
          ))}
          <button
            type="button"
            onClick={onClose}
            className="ml-auto h-9 shrink-0 rounded-md px-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 sm:ml-0 sm:mt-auto sm:text-left"
          >
            Close
          </button>
        </nav>
        <div className="min-h-0 flex-1 overflow-y-auto p-5 sm:p-6">
          {tab === 'general' && <General />}
          {tab === 'appearance' && <Appearance />}
          {tab === 'account' && <Account onClose={onClose} />}
          {tab === 'data' && <DataControls onClose={onClose} />}
          {tab === 'usage' && <UsageTab />}
        </div>
      </div>
    </Modal>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-6 last:mb-0">
      <h3 className="text-lg font-semibold text-slate-900">{title}</h3>
      <div className="mt-2 divide-y divide-slate-200">{children}</div>
    </section>
  )
}

function Row({
  label,
  description,
  children,
}: {
  label: string
  description?: string
  children: ReactNode
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 py-3">
      <div className="min-w-0 max-w-sm">
        <p className="text-sm font-semibold text-slate-900">{label}</p>
        {description && <p className="mt-0.5 text-sm text-slate-600">{description}</p>}
      </div>
      {children}
    </div>
  )
}

function General() {
  const user = useUser()
  const { updateProfile } = useAuth()
  const [error, setError] = useState<string | null>(null)
  const preferences = user.preferences

  async function save(patch: Partial<typeof preferences>) {
    setError(null)
    try {
      await updateProfile({ preferences: { ...preferences, ...patch } })
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <>
      <Section title="General">
        <div className="py-4">
          <EffortPicker
            label="Default effort"
            value={preferences.default_effort}
            onChange={(value) => void save({ default_effort: value })}
          />
          <p className="mt-2 text-sm text-slate-600">Used when you start a run. You can still change it each time.</p>
        </div>
        <Row
          label="Show demo options"
          description="Adds a field for giving a figure a weak first description, to show the repair loop during a demo."
        >
          <Switch
            aria-label="Show demo options"
            checked={preferences.show_demo_options}
            onCheckedChange={(checked) => void save({ show_demo_options: checked })}
            className="h-6 w-11 data-[state=unchecked]:bg-slate-300 [&>span]:size-5"
          />
        </Row>
      </Section>
      {error && <Alert tone="danger">{error}</Alert>}
    </>
  )
}

function Appearance() {
  const user = useUser()
  const { updateProfile } = useAuth()
  const [error, setError] = useState<string | null>(null)
  const preferences = user.preferences

  // Shown at once, then saved; put back if the save fails
  async function save(patch: Partial<typeof preferences>) {
    setError(null)
    const next = { ...preferences, ...patch }
    applyAppearance(cleanAppearance(next))
    try {
      await updateProfile({ preferences: next })
    } catch (e) {
      applyAppearance(cleanAppearance(preferences))
      setError(errorMessage(e))
    }
  }

  return (
    <>
      <Section title="Appearance">
        <div className="py-4">
          <AppearanceSettings
            theme={preferences.theme}
            textSize={preferences.text_size}
            contrast={preferences.contrast}
            onChange={(patch) => void save(patch)}
          />
        </div>
      </Section>
      {error && <Alert tone="danger">{error}</Alert>}
    </>
  )
}

function Account({ onClose }: { onClose: () => void }) {
  const user = useUser()
  const { updateProfile, signOut } = useAuth()
  const navigate = useNavigate()
  const [first, setFirst] = useState(user.first_name)
  const [last, setLast] = useState(user.last_name)
  const [nameMessage, setNameMessage] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null)
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [pwMessage, setPwMessage] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null)
  const [saving, setSaving] = useState(false)

  async function saveName(event: React.FormEvent) {
    event.preventDefault()
    setSaving(true)
    setNameMessage(null)
    try {
      await updateProfile({ first_name: first, last_name: last })
      setNameMessage({ tone: 'success', text: 'Name saved.' })
    } catch (e) {
      setNameMessage({ tone: 'danger', text: errorMessage(e) })
    } finally {
      setSaving(false)
    }
  }

  async function savePassword(event: React.FormEvent) {
    event.preventDefault()
    const problem = passwordProblem(next, confirm)
    if (problem) {
      setPwMessage({ tone: 'danger', text: problem })
      return
    }
    setSaving(true)
    setPwMessage(null)
    try {
      await api.changePassword(current, next, confirm)
      setCurrent('')
      setNext('')
      setConfirm('')
      setPwMessage({ tone: 'success', text: 'Password updated.' })
    } catch (e) {
      setPwMessage({ tone: 'danger', text: errorMessage(e) })
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <Section title="Account">
        <Row label="Username" description="Your TAMU username. It cannot be changed.">
          <span className="font-mono text-sm text-slate-700">{user.username}</span>
        </Row>
        {user.email && (
          <Row label="Email" description="Your TAMU email. You can also sign in with it.">
            <span className="text-sm text-slate-700">{user.email}</span>
          </Row>
        )}
        <form onSubmit={saveName} className="space-y-3 py-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <TextField label="First name" value={first} onChange={(e) => setFirst(e.target.value)} autoComplete="given-name" />
            <TextField label="Last name" value={last} onChange={(e) => setLast(e.target.value)} autoComplete="family-name" />
          </div>
          {nameMessage && <Alert tone={nameMessage.tone}>{nameMessage.text}</Alert>}
          <Button
            type="submit"
            loading={saving}
            disabled={!first.trim() || !last.trim() || (first === user.first_name && last === user.last_name)}
          >
            Save name
          </Button>
        </form>
        <Row label="Sign out" description={`Signed in as ${fullName(user)}.`}>
          <Button
            onClick={() => {
              onClose()
              void signOut().then(() => navigate('/'))
            }}
          >
            Sign out
          </Button>
        </Row>
      </Section>
      <Section title="Change password">
        <form onSubmit={savePassword} className="space-y-3 py-3">
          <PasswordField label="Current password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" />
          <PasswordField label="New password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" hint="At least 10 characters." />
          <PasswordField label="Confirm new password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" />
          {pwMessage && <Alert tone={pwMessage.tone}>{pwMessage.text}</Alert>}
          <Button type="submit" loading={saving} disabled={!current || !next || !confirm}>
            Update password
          </Button>
        </form>
      </Section>
    </>
  )
}

function DataControls({ onClose }: { onClose: () => void }) {
  const { clearUser } = useAuth()
  const navigate = useNavigate()
  const [dialog, setDialog] = useState<'projects' | 'account' | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  return (
    <>
      <Section title="Data controls">
        <Row
          label="Delete all projects"
          description="Removes every project, its files and all results. Your account stays."
        >
          <Button variant="danger" className="border border-red-300 dark:border-red-900" onClick={() => setDialog('projects')}>
            Delete all
          </Button>
        </Row>
        <Row
          label="Delete account"
          description="Permanently deletes your account and everything in it."
        >
          <Button variant="destructive" onClick={() => setDialog('account')}>
            Delete account
          </Button>
        </Row>
      </Section>
      {message && <Alert tone="success">{message}</Alert>}
      {dialog === 'projects' && (
        <ConfirmDialog
          title="Delete all projects?"
          confirmLabel="Delete all projects"
          typeToConfirm="delete"
          onClose={() => setDialog(null)}
          onConfirm={async () => {
            const result = await api.deleteAllProjects()
            setMessage(result.detail)
            navigate('/')
          }}
        >
          Every project you own, with its uploaded files and results, will be removed. This
          cannot be undone.
        </ConfirmDialog>
      )}
      {dialog === 'account' && (
        <ConfirmDialog
          title="Delete your account?"
          confirmLabel="Delete my account"
          askPassword
          onClose={() => setDialog(null)}
          onConfirm={async (password) => {
            await api.deleteAccount(password)
            onClose()
            clearUser()
            navigate('/')
          }}
        >
          Your account, all of your projects and all of their results will be permanently
          deleted. This cannot be undone.
        </ConfirmDialog>
      )}
    </>
  )
}

function UsageTab() {
  const [usage, setUsage] = useState<Usage | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    api
      .usage()
      .then(setUsage)
      .catch((e) => setError(errorMessage(e)))
  }, [])
  useEffect(load, [load])

  const stats = usage
    ? [
        ['Projects', String(usage.projects)],
        ['Runs', `${usage.succeeded_runs} of ${usage.runs} finished`],
        ['Spend this month', formatUsd(usage.cost_usd_this_month)],
        ['Spend, all time', formatUsd(usage.spent_usd)],
        ['Model use (tokens in / out)', `${usage.input_tokens.toLocaleString()} / ${usage.output_tokens.toLocaleString()}`],
      ]
    : []

  return (
    <Section title="Usage">
      {error && <Alert tone="danger">{error}</Alert>}
      {!usage && !error && <Skeleton className="h-40" />}
      {usage && <UsageLimit usage={usage} />}
      {usage && <MoreUsage usage={usage} onChange={load} />}
      {usage && (
        <dl className="divide-y divide-slate-100">
          {stats.map(([label, value]) => (
            <div key={label} className="flex items-center justify-between py-3 text-sm">
              <dt className="text-slate-700">{label}</dt>
              <dd className="font-semibold tabular-nums text-slate-900">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </Section>
  )
}

function UsageLimit({ usage }: { usage: Usage }) {
  const percent = limitUsedPercent(usage.limit_usd, usage.remaining_usd)
  const reached = usage.remaining_usd <= 0
  return (
    <div className="space-y-3 py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
        <p className="font-semibold text-slate-900">Lifetime usage limit</p>
        <p className="tabular-nums text-slate-700">
          <span className="font-semibold text-slate-900">{formatUsd(usage.limit_usd - usage.remaining_usd)}</span> of{' '}
          {formatUsd(usage.limit_usd)} used
        </p>
      </div>
      <div
        role="meter"
        aria-label="Usage limit used"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={`${formatUsd(usage.remaining_usd)} of ${formatUsd(usage.limit_usd)} left`}
        className="h-2 overflow-hidden rounded-full border border-slate-300 bg-slate-50"
      >
        <div
          className={cx('h-full', reached ? 'bg-danger-fill' : 'bg-brand-800')}
          style={{ width: `${percent}%` }}
        />
      </div>
      {reached ? (
        <Alert tone="danger">
          This account has used its {formatUsd(usage.limit_usd)} lifetime limit, so no more runs can start.
          Earlier results can still be viewed and downloaded.
        </Alert>
      ) : (
        <p className="text-sm text-slate-600">
          {formatUsd(usage.remaining_usd)} left. The limit does not reset, and runs stop when it is reached. Running a file again,
          not from scratch, reuses earlier answers, so it usually costs nothing.
        </p>
      )}
    </div>
  )
}

function MoreUsage({ usage, onChange }: { usage: Usage; onChange: () => void }) {
  const [asking, setAsking] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function withdraw() {
    setError(null)
    try {
      setMessage((await api.withdrawUsageRequest()).detail)
      onChange()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <div className="space-y-3 border-t border-slate-200 py-4">
      {usage.requested_usd !== null ? (
        <Alert
          tone="info"
          title={`You asked for ${formatUsd(usage.requested_usd)} more`}
          action={
            <div className="flex shrink-0 gap-1">
              <Button size="sm" variant="ghost" onClick={() => setAsking(true)}>
                Change
              </Button>
              <Button size="sm" variant="ghost" onClick={() => void withdraw()}>
                Withdraw
              </Button>
            </div>
          }
        >
          {usage.requested_at ? `Sent ${relativeTime(usage.requested_at)}. ` : ''}An admin will look at it and add to your
          limit.
        </Alert>
      ) : (
        <Row label="Need more?" description="Ask an admin to add to your usage limit.">
          <Button onClick={() => setAsking(true)}>Request more usage</Button>
        </Row>
      )}
      {message && <Alert tone="success">{message}</Alert>}
      {error && <Alert tone="danger">{error}</Alert>}
      {asking && (
        <RequestUsageDialog
          usage={usage}
          onClose={() => setAsking(false)}
          onSent={() => {
            setMessage(null)
            onChange()
          }}
        />
      )}
    </div>
  )
}

function RequestUsageDialog({
  usage,
  onClose,
  onSent,
}: {
  usage: Usage
  onClose: () => void
  onSent: () => void
}) {
  const [amount, setAmount] = useState(usage.requested_usd ? usage.requested_usd.toFixed(2) : '')
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    const dollars = parseDollars(amount)
    if (dollars === null || dollars > 500) {
      setProblem('Enter an amount in dollars between $0.01 and $500, such as 10.')
      return
    }
    setBusy(true)
    try {
      await api.requestUsage(dollars)
      onSent()
      onClose()
    } catch (e) {
      setProblem(errorMessage(e))
      setBusy(false)
    }
  }

  return (
    <Modal title="Request more usage" onClose={onClose}>
      <form onSubmit={submit} className="space-y-5 px-6 pb-6 pt-4" noValidate>
        <p className="text-sm text-slate-700">
          You have {formatUsd(usage.remaining_usd)} left of {formatUsd(usage.limit_usd)}. How much more do you need? A
          deck usually costs between $0.20 and $0.50.
        </p>
        <TextField
          label="Amount needed, in dollars"
          inputMode="decimal"
          value={amount}
          onChange={(event) => setAmount(event.target.value)}
          placeholder="10.00"
          error={problem}
          autoFocus
        />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy}>
            {usage.requested_usd !== null ? 'Update request' : 'Send request'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
