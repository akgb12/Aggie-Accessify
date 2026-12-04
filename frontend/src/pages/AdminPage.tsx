import {
  Check,
  Copy,
  EllipsisVertical,
  Inbox,
  KeyRound,
  Pencil,
  Plus,
  ShieldCheck,
  UserRound,
  UsersRound,
  Wallet,
} from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { adminApi } from '../api'
import { balanceAfter, formatUsd, fullName, parseDollars } from '../account'
import { useUser } from '../authContext'
import { cx } from '../components/classes'
import ConfirmDialog from '../components/ConfirmDialog'
import Modal from '../components/Modal'
import { TextField } from '../components/fields'
import { Alert, Badge, Button, EmptyState, PageHeader, Skeleton } from '../components/ui'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/kit/dropdown-menu'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/kit/tabs'
import { errorMessage } from '../errors'
import { relativeTime } from '../format'
import { useDocumentTitle } from '../hooks'
import type { AccessCode, AccountRequest, AdminOverview, AdminUser, Role } from '../types'

type Section = 'requests' | 'users' | 'codes'

interface AdminData {
  overview: AdminOverview
  requests: AccountRequest[]
  users: AdminUser[]
  codes: AccessCode[]
}

const TAB_CLASSES =
  'h-9 flex-none gap-2 rounded-sm px-3 font-semibold text-slate-600 data-[state=active]:text-slate-900 data-[state=active]:shadow-none data-[state=active]:ring-1 data-[state=active]:ring-slate-300'

function personName(user: Pick<AdminUser, 'first_name' | 'last_name' | 'username'>): string {
  return fullName(user) || user.username
}

export default function AdminPage() {
  const [data, setData] = useState<AdminData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [section, setSection] = useState<Section>('requests')
  useDocumentTitle('Admin')

  // Bumped after every change, so the page loads the new state
  const [version, setVersion] = useState(0)
  useEffect(() => {
    Promise.all([adminApi.overview(), adminApi.requests(), adminApi.users(), adminApi.accessCodes()])
      .then(([overview, requests, users, codes]) => {
        setData({ overview, requests, users, codes })
        setError(null)
      })
      .catch((e) => setError(errorMessage(e)))
  }, [version])

  // After any change: say what happened and show the new state
  const done = useCallback((message: string) => {
    setNotice(message)
    setVersion((current) => current + 1)
  }, [])

  return (
    <div>
      <PageHeader
        display
        title="Admin"
        subtitle="Who has an account, who can make one, and what they have asked for. Only admins see this page."
      />

      {error && (
        <div className="mb-6">
          <Alert tone="danger" title="The admin page could not be loaded">
            {error} Refresh the page to try again.
          </Alert>
        </div>
      )}

      {!data && !error && (
        <div aria-hidden className="space-y-6">
          <Skeleton className="h-36" />
          <Skeleton className="h-10 w-96" />
          <Skeleton className="h-48" />
        </div>
      )}

      {data && (
        <>
          <KeySummary overview={data.overview} onChanged={done} />
          {notice && (
            <div className="mt-6">
              <Alert tone="success" action={<DismissButton onClick={() => setNotice(null)} />}>
                {notice}
              </Alert>
            </div>
          )}
          <Tabs value={section} onValueChange={(next) => setSection(next as Section)} className="mt-8 gap-0">
            <TabsList aria-label="Admin sections" className="h-11 w-full justify-start gap-1 rounded-md p-1 sm:w-fit">
              <TabsTrigger value="requests" className={TAB_CLASSES}>
                Requests
                <Count value={data.requests.length} highlight />
              </TabsTrigger>
              <TabsTrigger value="users" className={TAB_CLASSES}>
                Users
                <Count value={data.users.length} />
              </TabsTrigger>
              <TabsTrigger value="codes" className={TAB_CLASSES}>
                Access codes
                <Count value={data.codes.length} />
              </TabsTrigger>
            </TabsList>
            <TabsContent value="requests" className="mt-6">
              <Requests requests={data.requests} onDone={done} />
            </TabsContent>
            <TabsContent value="users" className="mt-6">
              <Users users={data.users} onDone={done} />
            </TabsContent>
            <TabsContent value="codes" className="mt-6">
              <AccessCodes codes={data.codes} onDone={done} />
            </TabsContent>
          </Tabs>
        </>
      )}
    </div>
  )
}

function Count({ value, highlight = false }: { value: number; highlight?: boolean }) {
  return (
    <Badge tone={highlight && value > 0 ? 'brand' : 'neutral'} className="tabular-nums">
      {value}
    </Badge>
  )
}

function DismissButton({ onClick }: { onClick: () => void }) {
  return (
    <Button size="sm" variant="ghost" onClick={onClick}>
      Dismiss
    </Button>
  )
}

function KeySummary({ overview, onChanged }: { overview: AdminOverview; onChanged: (message: string) => void }) {
  const [editing, setEditing] = useState(false)
  const percent = overview.budget_usd > 0 ? Math.min(100, (overview.spent_usd / overview.budget_usd) * 100) : 0
  const overPromised = overview.budget_usd > 0 && overview.allowances_left_usd > overview.left_usd
  const known = overview.budget_usd > 0
  const stats: { label: string; value: string; hint: string }[] = [
    {
      label: 'On the key',
      value: known ? formatUsd(overview.budget_usd) : 'Not set',
      hint: 'What the model API key holds',
    },
    { label: 'Spent', value: formatUsd(overview.spent_usd), hint: 'By every run, all accounts' },
    {
      label: 'Left on the key',
      value: known ? formatUsd(Math.max(0, overview.left_usd)) : 'Not set',
      hint: 'Before the key runs out',
    },
    {
      label: 'Left in allowances',
      value: formatUsd(overview.allowances_left_usd),
      hint: `What ${overview.accounts} ${overview.accounts === 1 ? 'account' : 'accounts'} could still spend`,
    },
  ]

  return (
    <section aria-labelledby="key-heading" className="rounded-lg border border-slate-200 bg-background">
      <header className="flex flex-wrap items-start justify-between gap-3 px-5 pt-4">
        <div className="flex items-center gap-2">
          <Wallet aria-hidden className="h-5 w-5 text-slate-600" />
          <h2 id="key-heading" className="text-base font-semibold text-slate-900">
            Model API key
          </h2>
        </div>
        <Button size="sm" icon={<Pencil aria-hidden className="h-4 w-4" />} onClick={() => setEditing(true)}>
          Edit amount on the key
        </Button>
      </header>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 px-5 pt-4 lg:grid-cols-4">
        {stats.map((stat) => (
          <div key={stat.label}>
            <dt className="text-sm text-slate-600">{stat.label}</dt>
            <dd className="mt-1 text-2xl font-semibold tabular-nums tracking-tight text-slate-900">{stat.value}</dd>
            <dd className="mt-0.5 text-xs text-slate-600">{stat.hint}</dd>
          </div>
        ))}
      </dl>
      <div className="space-y-3 px-5 pb-5 pt-4">
        {known ? (
          <div
            role="meter"
            aria-label="Model key used"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(percent)}
            aria-valuetext={`${formatUsd(overview.spent_usd)} of ${formatUsd(overview.budget_usd)} spent`}
            className="h-2 overflow-hidden rounded-full border border-slate-300 bg-slate-50"
          >
            <div
              className={cx('h-full', percent >= 90 ? 'bg-danger-fill' : 'bg-brand-800')}
              style={{ width: `${percent}%` }}
            />
          </div>
        ) : (
          <Alert tone="info">
            Enter what the key holds, from the model provider&rsquo;s billing page, to see what is left on it.
          </Alert>
        )}
        {overPromised && (
          <Alert tone="warning" title="The allowances add up to more than the key holds">
            Accounts could still spend {formatUsd(overview.allowances_left_usd)}, but only{' '}
            {formatUsd(Math.max(0, overview.left_usd))} is left on the key. Add money to the key before adding to anyone&rsquo;s
            limit.
          </Alert>
        )}
      </div>
      {editing && <BudgetDialog overview={overview} onClose={() => setEditing(false)} onSaved={onChanged} />}
    </section>
  )
}

function BudgetDialog({
  overview,
  onClose,
  onSaved,
}: {
  overview: AdminOverview
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const [amount, setAmount] = useState(overview.budget_usd > 0 ? overview.budget_usd.toFixed(2) : '')
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    const dollars = amount.trim() === '0' ? 0 : parseDollars(amount)
    if (dollars === null) {
      setProblem('Enter an amount in dollars, such as 25.')
      return
    }
    setBusy(true)
    try {
      await adminApi.setBudget(dollars)
      onSaved(`The key now holds ${formatUsd(dollars)}.`)
      onClose()
    } catch (e) {
      setProblem(errorMessage(e))
      setBusy(false)
    }
  }

  return (
    <Modal title="Amount on the key" onClose={onClose}>
      <form onSubmit={submit} className="space-y-5 px-6 pb-6 pt-4" noValidate>
        <p className="text-sm text-slate-700">
          The total put on the model API key, as the provider&rsquo;s billing page shows it. Runs have spent{' '}
          {formatUsd(overview.spent_usd)} of it so far.
        </p>
        <TextField
          label="Total on the key, in dollars"
          inputMode="decimal"
          value={amount}
          onChange={(event) => setAmount(event.target.value)}
          placeholder="25.00"
          error={problem}
          autoFocus
        />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy}>
            Save amount
          </Button>
        </div>
      </form>
    </Modal>
  )
}

// One list per section, laid out like the projects list: a header row on wide screens, and
// each row's details stacked under its name on narrow ones
function List({ columns, header, children }: { columns: string; header: ReactNode[]; children: ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-200">
      <div
        className={cx(
          'hidden gap-4 border-b border-slate-200 bg-slate-50 px-4 py-2 text-sm font-semibold text-slate-700 md:grid',
          columns,
        )}
      >
        {header.map((cell, index) => (
          <span key={index}>{cell}</span>
        ))}
      </div>
      <ul className="divide-y divide-slate-200">{children}</ul>
    </div>
  )
}

function Person({ user, you = false }: { user: AdminUser; you?: boolean }) {
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-2 truncate font-semibold text-slate-900">
        <span className="truncate">{personName(user)}</span>
        {you && <Badge>You</Badge>}
      </p>
      <p className="truncate text-sm text-slate-600">{user.email ?? user.username}</p>
    </div>
  )
}

const REQUEST_COLUMNS = 'md:grid-cols-[minmax(0,1fr)_12rem_8rem_15rem]'

function Requests({ requests, onDone }: { requests: AccountRequest[]; onDone: (message: string) => void }) {
  const [approving, setApproving] = useState<AccountRequest | null>(null)
  const [resetting, setResetting] = useState<AdminUser | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function dismiss(item: AccountRequest) {
    setError(null)
    try {
      onDone((await adminApi.dismissRequest(item.id)).detail)
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  if (requests.length === 0) {
    return (
      <EmptyState icon={<Inbox aria-hidden className="h-6 w-6" />} title="No requests right now">
        When someone asks for more usage or a password reset, it shows up here.
      </EmptyState>
    )
  }

  return (
    <>
      {error && (
        <div className="mb-4">
          <Alert tone="danger">{error}</Alert>
        </div>
      )}
      <List columns={REQUEST_COLUMNS} header={['Person', 'Asked for', 'Sent', <span key="actions" className="sr-only">Actions</span>]}>
        {requests.map((item) => (
          <li key={item.id} className={cx('grid items-center gap-x-4 gap-y-2 px-4 py-3', REQUEST_COLUMNS)}>
            <Person user={item.user} />
            <p className="text-sm text-slate-900">
              {item.kind === 'usage' ? (
                <>
                  <span className="font-semibold tabular-nums">{formatUsd(item.amount_usd ?? 0)}</span> more usage
                </>
              ) : (
                <span className="font-semibold">A password reset</span>
              )}
            </p>
            <p className="text-sm text-slate-600">{relativeTime(item.created_at)}</p>
            <div className="flex gap-2 md:justify-end">
              {item.kind === 'usage' ? (
                <Button size="sm" variant="primary" onClick={() => setApproving(item)}>
                  Add usage
                </Button>
              ) : (
                <Button size="sm" variant="primary" onClick={() => setResetting(item.user)}>
                  Make reset code
                </Button>
              )}
              <Button size="sm" onClick={() => void dismiss(item)} aria-label={`Close the request from ${personName(item.user)} without doing anything`}>
                Close
              </Button>
            </div>
          </li>
        ))}
      </List>
      {approving && (
        <AddUsageDialog
          user={approving.user}
          requested={approving.amount_usd}
          onClose={() => setApproving(null)}
          onAdd={(dollars) => adminApi.approveUsage(approving.id, dollars)}
          onDone={onDone}
        />
      )}
      {resetting && <ResetCodeDialog user={resetting} onClose={() => setResetting(null)} onDone={onDone} />}
    </>
  )
}

function AddUsageDialog({
  user,
  requested,
  onClose,
  onAdd,
  onDone,
}: {
  user: AdminUser
  requested: number | null
  onClose: () => void
  onAdd: (dollars: number) => Promise<{ detail: string }>
  onDone: (message: string) => void
}) {
  const [amount, setAmount] = useState(requested ? requested.toFixed(2) : '')
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const dollars = parseDollars(amount)
  const after = balanceAfter(user, dollars)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (dollars === null || dollars > 1000) {
      setProblem('Enter an amount in dollars between $0.01 and $1,000, such as 10.')
      return
    }
    setBusy(true)
    try {
      onDone((await onAdd(dollars)).detail)
      onClose()
    } catch (e) {
      setProblem(errorMessage(e))
      setBusy(false)
    }
  }

  return (
    <Modal title={`Add usage for ${personName(user)}`} onClose={onClose}>
      <form onSubmit={submit} className="space-y-5 px-6 pb-6 pt-4" noValidate>
        {requested !== null && (
          <p className="text-sm text-slate-700">
            They asked for <span className="font-semibold">{formatUsd(requested)}</span> more. You can add a different
            amount.
          </p>
        )}
        <TextField
          label="Amount to add, in dollars"
          inputMode="decimal"
          value={amount}
          onChange={(event) => {
            setAmount(event.target.value)
            setProblem(null)
          }}
          placeholder="10.00"
          error={problem}
          autoFocus
        />
        <dl
          className="divide-y divide-slate-200 overflow-hidden rounded-lg border border-slate-200 text-sm"
          aria-live="polite"
        >
          <div className="flex items-center justify-between gap-4 px-4 py-3">
            <dt className="text-slate-700">Balance now</dt>
            <dd className="tabular-nums text-slate-900">
              <span className="font-semibold">{formatUsd(user.remaining_usd)}</span> left of {formatUsd(user.limit_usd)}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-4 bg-slate-50 px-4 py-3">
            <dt className="font-semibold text-slate-900">
              {dollars !== null ? `After adding ${formatUsd(dollars)}` : 'After adding'}
            </dt>
            <dd className="tabular-nums text-slate-900">
              <span className="font-semibold">{formatUsd(after.remaining)}</span> left of {formatUsd(after.limit)}
            </dd>
          </div>
        </dl>
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy} disabled={dollars === null}>
            {dollars !== null ? `Add ${formatUsd(dollars)}` : 'Add usage'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <Button
      size="sm"
      variant="ghost"
      aria-label={copied ? `${label} copied` : `Copy ${label}`}
      icon={copied ? <Check aria-hidden className="h-4 w-4 text-success" /> : <Copy aria-hidden className="h-4 w-4" />}
      onClick={() =>
        void navigator.clipboard.writeText(text).then(() => {
          setCopied(true)
          window.setTimeout(() => setCopied(false), 2000)
        })
      }
    >
      <span aria-live="polite">{copied ? 'Copied' : 'Copy'}</span>
    </Button>
  )
}

function CodeBox({ code, label }: { code: string; label: string }) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-lg border border-slate-300 bg-slate-50 px-4 py-3">
      <span className="font-mono text-lg font-semibold tracking-wider text-slate-900">{code}</span>
      <CopyButton text={code} label={label} />
    </div>
  )
}

function ResetCodeDialog({
  user,
  onClose,
  onDone,
}: {
  user: AdminUser
  onClose: () => void
  onDone: (message: string) => void
}) {
  const [code, setCode] = useState<{ code: string; detail: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const name = personName(user)

  async function make() {
    setBusy(true)
    setError(null)
    try {
      setCode(await adminApi.makeResetCode(user.id))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  function close() {
    if (code) onDone(code.detail)
    onClose()
  }

  return (
    <Modal title={`Reset code for ${name}`} onClose={close}>
      <div className="space-y-5 px-6 pb-6 pt-4">
        {code ? (
          <>
            <CodeBox code={code.code} label="reset code" />
            <p className="text-sm text-slate-700">
              Give this code to {name} by email or in person. They enter it with a new password on the sign-in page,
              under &ldquo;Forgot your password?&rdquo;. It works once, expires in 3 days, and is not shown again.
            </p>
          </>
        ) : (
          <p className="text-sm text-slate-700">
            {name} ({user.email ?? user.username}) gets a one-time code to set a new password. Any earlier reset code
            for them stops working.
          </p>
        )}
        {error && <Alert tone="danger">{error}</Alert>}
        <div className="flex justify-end gap-2">
          {code ? (
            <Button variant="primary" onClick={close}>
              Done
            </Button>
          ) : (
            <>
              <Button onClick={onClose}>Cancel</Button>
              <Button variant="primary" loading={busy} icon={<KeyRound aria-hidden className="h-4 w-4" />} onClick={() => void make()}>
                Make reset code
              </Button>
            </>
          )}
        </div>
      </div>
    </Modal>
  )
}

const USER_COLUMNS = 'grid-cols-[minmax(0,1fr)_2.5rem] md:grid-cols-[minmax(0,1fr)_7rem_11rem_8rem_2.5rem]'

function Users({ users, onDone }: { users: AdminUser[]; onDone: (message: string) => void }) {
  const me = useUser()
  const [adding, setAdding] = useState<AdminUser | null>(null)
  const [resetting, setResetting] = useState<AdminUser | null>(null)
  const [changing, setChanging] = useState<{ user: AdminUser; role: Role } | null>(null)

  if (users.length === 0) {
    return (
      <EmptyState icon={<UsersRound aria-hidden className="h-6 w-6" />} title="No accounts yet">
        People who sign up with an access code show up here.
      </EmptyState>
    )
  }

  return (
    <>
      <List columns={USER_COLUMNS} header={['Person', 'Role', 'Usage', 'Joined', <span key="actions" className="sr-only">Actions</span>]}>
        {users.map((user) => {
          const used = Math.max(0, user.limit_usd - user.remaining_usd)
          return (
            <li key={user.id} className={cx('grid items-center gap-x-4 gap-y-1 px-4 py-3', USER_COLUMNS)}>
              <Person user={user} you={user.id === me.id} />
              <div className="col-start-1 md:col-start-auto">
                {user.role === 'admin' ? (
                  <Badge tone="brand">
                    <ShieldCheck aria-hidden className="h-3.5 w-3.5" />
                    Admin
                  </Badge>
                ) : (
                  <Badge>
                    <UserRound aria-hidden className="h-3.5 w-3.5" />
                    User
                  </Badge>
                )}
              </div>
              <p className="col-start-1 text-sm tabular-nums text-slate-700 md:col-start-auto">
                <span className="font-semibold text-slate-900">{formatUsd(used)}</span> of {formatUsd(user.limit_usd)} used
              </p>
              <p className="col-start-1 text-sm text-slate-600 md:col-start-auto">
                <span className="md:hidden">Joined </span>
                {relativeTime(user.created_at)}
              </p>
              <div className="col-start-2 row-span-4 row-start-1 md:col-start-auto md:row-span-1 md:row-start-auto">
                <DropdownMenu>
                  <DropdownMenuTrigger
                    aria-label={`Actions for ${personName(user)}`}
                    className="flex h-9 w-9 items-center justify-center rounded-md text-slate-600 hover:bg-slate-100 hover:text-slate-900 data-[state=open]:bg-slate-100"
                  >
                    <EllipsisVertical aria-hidden className="h-4 w-4" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-52">
                    <DropdownMenuItem onSelect={() => setAdding(user)}>
                      <Plus aria-hidden className="h-4 w-4" />
                      Add usage
                    </DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => setResetting(user)}>
                      <KeyRound aria-hidden className="h-4 w-4" />
                      Make reset code
                    </DropdownMenuItem>
                    <DropdownMenuSeparator />
                    {user.role === 'admin' ? (
                      <DropdownMenuItem onSelect={() => setChanging({ user, role: 'user' })}>
                        <UserRound aria-hidden className="h-4 w-4" />
                        Make a user
                      </DropdownMenuItem>
                    ) : (
                      <DropdownMenuItem onSelect={() => setChanging({ user, role: 'admin' })}>
                        <ShieldCheck aria-hidden className="h-4 w-4" />
                        Make an admin
                      </DropdownMenuItem>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            </li>
          )
        })}
      </List>
      {adding && (
        <AddUsageDialog
          user={adding}
          requested={null}
          onClose={() => setAdding(null)}
          onAdd={(dollars) => adminApi.addUsage(adding.id, dollars)}
          onDone={onDone}
        />
      )}
      {resetting && <ResetCodeDialog user={resetting} onClose={() => setResetting(null)} onDone={onDone} />}
      {changing && (
        <ConfirmDialog
          title={changing.role === 'admin' ? 'Make this person an admin?' : 'Make this person a user?'}
          confirmLabel={changing.role === 'admin' ? 'Make an admin' : 'Make a user'}
          onClose={() => setChanging(null)}
          onConfirm={async () => {
            await adminApi.setRole(changing.user.id, changing.role)
            if (changing.user.id === me.id && changing.role === 'user') {
              // Without the role this page is gone; the app reloads as a user
              window.location.assign('/')
              return
            }
            onDone(
              `${personName(changing.user)} is now ${changing.role === 'admin' ? 'an admin' : 'a user'}.`,
            )
          }}
        >
          {changing.role === 'admin'
            ? `${personName(changing.user)} will see this page and can add usage, make access codes and change roles.`
            : changing.user.id === me.id
              ? 'You will lose access to this page. Another admin can give it back.'
              : `${personName(changing.user)} will no longer see this page.`}
        </ConfirmDialog>
      )}
    </>
  )
}

const CODE_COLUMNS = 'md:grid-cols-[minmax(0,1fr)_12rem_10rem]'

function AccessCodes({ codes, onDone }: { codes: AccessCode[]; onDone: (message: string) => void }) {
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function make() {
    setBusy(true)
    setError(null)
    try {
      const code = await adminApi.makeAccessCode()
      onDone(`Made access code ${code.code}. It works once and expires ${relativeTime(code.expires_at)}.`)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const generate = (
    <Button variant="primary" loading={busy} icon={<Plus aria-hidden className="h-4 w-4" />} onClick={() => void make()}>
      Generate access code
    </Button>
  )

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-2xl text-sm text-slate-600">
          Give a code to the person who needs an account, by email or in person. Each code makes one account, then
          leaves this list. A code nobody uses expires after 14 days.
        </p>
        {codes.length > 0 && generate}
      </div>
      {error && <Alert tone="danger">{error}</Alert>}
      {codes.length === 0 ? (
        <EmptyState icon={<KeyRound aria-hidden className="h-6 w-6" />} title="No active access codes" action={generate}>
          Generate one when someone asks for an account.
        </EmptyState>
      ) : (
        <List columns={CODE_COLUMNS} header={['Code', 'Made by', 'Expires']}>
          {codes.map((code) => (
            <li key={code.id} className={cx('grid items-center gap-x-4 gap-y-1 px-4 py-3', CODE_COLUMNS)}>
              <div className="flex items-center gap-2">
                <span className="font-mono font-semibold tracking-wider text-slate-900">{code.code}</span>
                <CopyButton text={code.code} label={`access code ${code.code}`} />
              </div>
              <p className="text-sm text-slate-600">{code.created_by ?? 'Former admin'}</p>
              <p className="text-sm text-slate-600">{relativeTime(code.expires_at)}</p>
            </li>
          ))}
        </List>
      )}
    </div>
  )
}
