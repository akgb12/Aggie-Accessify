import { ArrowLeft, Info } from 'lucide-react'
import { useState } from 'react'
import { api, ApiError } from '../api'
import { emailProblem, MIN_PASSWORD_LENGTH, passwordProblem, usernameProblem } from '../account'
import { useAuth } from '../authContext'
import { PasswordField, TextField } from '../components/fields'
import { Alert, Button } from '../components/ui'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/kit/tabs'
import { errorMessage } from '../errors'
import { useDocumentTitle } from '../hooks'

type View = 'signin' | 'register' | 'forgot' | 'reset'
// Problems are keyed by the server's field names, so its answers land on the right field
type Problems = Partial<Record<string, string>>

const MISMATCH = 'The two passwords do not match.'
const TITLES: Record<View, string> = {
  signin: 'Sign in',
  register: 'Create an account',
  forgot: 'Reset your password',
  reset: 'Reset your password',
}
const TAB_CLASSES =
  'rounded-sm font-semibold text-slate-600 data-[state=active]:text-slate-900 data-[state=active]:shadow-none data-[state=active]:ring-1 data-[state=active]:ring-slate-300'

function passwordProblems(password: string, confirm: string, field = 'password'): Problems {
  if (!password) return { [field]: 'Enter a password.' }
  const problem = passwordProblem(password, confirm)
  if (problem === MISMATCH) return { confirm_password: problem }
  return problem ? { [field]: problem } : {}
}

// A server answer about one field goes under that field; anything else goes in the alert
function apply(
  error: unknown,
  setProblems: (problems: Problems) => void,
  setError: (message: string | null) => void,
) {
  if (error instanceof ApiError && error.field) setProblems({ [error.field]: error.message })
  else setError(errorMessage(error))
}

export default function LoginPage() {
  const [view, setView] = useState<View>('signin')
  useDocumentTitle(TITLES[view])

  return (
    <div className="min-h-full bg-slate-50 px-4 py-12 sm:py-16">
      <div className="mx-auto w-full max-w-md">
        <h1 className="font-display-caps text-3xl text-slate-900">{TITLES[view]}</h1>
        <p className="mt-2 text-base text-slate-600">
          Aggie Accessify makes your course materials accessible: slides, documents, PDFs, web pages and notes. It
          describes figures, fixes headings, titles and reading order, and gives you back the same file.
        </p>

        <div className="mt-8 rounded-lg border border-slate-200 bg-background p-6 sm:p-8">
          {view === 'signin' || view === 'register' ? (
            // The form is the panel the two tabs control
            <Tabs value={view} onValueChange={(next) => setView(next as View)}>
              <TabsList aria-label="Sign in or create an account" className="h-10 w-full rounded-md p-1">
                <TabsTrigger value="signin" className={TAB_CLASSES}>
                  Sign in
                </TabsTrigger>
                <TabsTrigger value="register" className={TAB_CLASSES}>
                  Create account
                </TabsTrigger>
              </TabsList>
              <TabsContent
                value={view}
                className="mt-6 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring"
              >
                {view === 'signin' ? <SignIn onForgot={() => setView('forgot')} /> : <Register />}
              </TabsContent>
            </Tabs>
          ) : (
            <PasswordHelp view={view} onView={setView} />
          )}
        </div>

        <p className="mt-6 flex gap-2 text-sm text-slate-600">
          <Info aria-hidden className="h-4 w-4 shrink-0 translate-y-0.5" />
          <span>
            Signing in with a password is temporary until Texas A&amp;M single sign on is connected. Do not reuse your NetID
            password here.
          </span>
        </p>
      </div>
    </div>
  )
}

function SignIn({ onForgot }: { onForgot: () => void }) {
  const { signIn } = useAuth()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [problems, setProblems] = useState<Problems>({})
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    const found: Problems = {}
    if (!username.trim()) found.username = 'Enter your TAMU username or email.'
    if (!password) found.password = 'Enter your password.'
    setProblems(found)
    if (Object.keys(found).length > 0) return
    setBusy(true)
    try {
      await signIn(username, password)
    } catch (e) {
      setError(errorMessage(e))
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-5" noValidate>
      <TextField
        label="TAMU username or email"
        value={username}
        onChange={(event) => setUsername(event.target.value)}
        autoComplete="username"
        autoCapitalize="none"
        spellCheck={false}
        error={problems.username}
        required
        autoFocus
      />
      <div>
        <PasswordField
          label="Password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          autoComplete="current-password"
          error={problems.password}
          required
        />
        <button
          type="button"
          onClick={onForgot}
          className="mt-2 rounded text-sm font-semibold text-link underline-offset-4 hover:underline"
        >
          Forgot your password?
        </button>
      </div>
      {error && <Alert tone="danger">{error}</Alert>}
      <Button type="submit" variant="primary" className="h-10 w-full text-base" loading={busy}>
        Sign in
      </Button>
    </form>
  )
}

function Register() {
  const { register } = useAuth()
  const [step, setStep] = useState<'details' | 'code'>('details')
  const [firstName, setFirstName] = useState('')
  const [lastName, setLastName] = useState('')
  const [email, setEmail] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [code, setCode] = useState('')
  const [problems, setProblems] = useState<Problems>({})
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const details = {
    username,
    email,
    first_name: firstName,
    last_name: lastName,
    password,
    confirm_password: confirm,
  }

  async function next(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    const found: Problems = {}
    if (!firstName.trim()) found.first_name = 'Enter your first name.'
    if (!lastName.trim()) found.last_name = 'Enter your last name.'
    const badEmail = emailProblem(email)
    if (badEmail) found.email = badEmail
    const badUsername = username.trim() ? usernameProblem(username) : 'Enter your TAMU username.'
    if (badUsername) found.username = badUsername
    Object.assign(found, passwordProblems(password, confirm))
    setProblems(found)
    if (Object.keys(found).length > 0) return
    setBusy(true)
    try {
      await api.checkRegistration(details)
      setStep('code')
    } catch (e) {
      apply(e, setProblems, setError)
    } finally {
      setBusy(false)
    }
  }

  async function create(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    if (!code.trim()) {
      setProblems({ access_code: 'Enter the access code an admin gave you.' })
      return
    }
    setBusy(true)
    try {
      await register({ ...details, access_code: code })
    } catch (e) {
      // A detail that changed since the first step, such as a username just taken, is fixed there
      if (e instanceof ApiError && e.field && e.field !== 'access_code') setStep('details')
      apply(e, setProblems, setError)
      setBusy(false)
    }
  }

  if (step === 'code') {
    return (
      <form onSubmit={create} className="space-y-5" noValidate>
        <div>
          <p className="text-sm font-semibold text-slate-600">Step 2 of 2</p>
          <p className="mt-1 text-sm text-slate-700">
            Creating an account for{' '}
            <span className="font-semibold text-slate-900">
              {firstName.trim()} {lastName.trim()}
            </span>{' '}
            ({email.trim().toLowerCase()}).
          </p>
        </div>
        <TextField
          label="Access code"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          autoComplete="off"
          autoCapitalize="characters"
          spellCheck={false}
          className="font-mono uppercase tracking-wider"
          hint="An Aggie Accessify admin gives you this code. It looks like K7QM-X2RD-9TPA and works once."
          error={problems.access_code}
          required
          autoFocus
        />
        {error && <Alert tone="danger">{error}</Alert>}
        <div className="flex gap-2">
          <Button
            className="h-10"
            icon={<ArrowLeft aria-hidden className="h-4 w-4" />}
            onClick={() => {
              setProblems({})
              setError(null)
              setStep('details')
            }}
          >
            Back
          </Button>
          <Button type="submit" variant="primary" className="h-10 flex-1 text-base" loading={busy}>
            Create account
          </Button>
        </div>
      </form>
    )
  }

  return (
    <form onSubmit={next} className="space-y-5" noValidate>
      <div>
        <p className="text-sm font-semibold text-slate-600">Step 1 of 2</p>
        <p className="mt-1 text-sm text-slate-700">
          Accounts are for Texas A&amp;M students, faculty and staff. You will also need an access code from an admin.
        </p>
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField
          label="First name"
          value={firstName}
          onChange={(event) => setFirstName(event.target.value)}
          autoComplete="given-name"
          hint="The name you go by."
          error={problems.first_name}
          required
          autoFocus
        />
        <TextField
          label="Last name"
          value={lastName}
          onChange={(event) => setLastName(event.target.value)}
          autoComplete="family-name"
          error={problems.last_name}
          required
        />
      </div>
      <TextField
        label="TAMU email"
        type="email"
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        autoComplete="email"
        autoCapitalize="none"
        spellCheck={false}
        error={problems.email}
        required
      />
      <TextField
        label="TAMU username"
        value={username}
        onChange={(event) => setUsername(event.target.value)}
        autoComplete="username"
        autoCapitalize="none"
        spellCheck={false}
        error={problems.username}
        required
      />
      <PasswordField
        label="Password"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        autoComplete="new-password"
        hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
        error={problems.password}
        required
      />
      <PasswordField
        label="Confirm password"
        value={confirm}
        onChange={(event) => setConfirm(event.target.value)}
        autoComplete="new-password"
        error={problems.confirm_password}
        required
      />
      {error && <Alert tone="danger">{error}</Alert>}
      <Button type="submit" variant="primary" className="h-10 w-full text-base" loading={busy}>
        Continue
      </Button>
    </form>
  )
}

function PasswordHelp({ view, onView }: { view: 'forgot' | 'reset'; onView: (view: View) => void }) {
  const { resetPassword } = useAuth()
  const [username, setUsername] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [problems, setProblems] = useState<Problems>({})
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function ask(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    if (!username.trim()) {
      setProblems({ username: 'Enter your TAMU username or email.' })
      return
    }
    setProblems({})
    setBusy(true)
    try {
      setSent((await api.requestPasswordReset(username)).detail)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  async function reset(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    const found: Problems = {}
    if (!username.trim()) found.username = 'Enter your TAMU username or email.'
    if (!code.trim()) found.code = 'Enter the reset code an admin gave you.'
    Object.assign(found, passwordProblems(password, confirm, 'new_password'))
    setProblems(found)
    if (Object.keys(found).length > 0) return
    setBusy(true)
    try {
      await resetPassword({ username, code, new_password: password, confirm_password: confirm })
    } catch (e) {
      apply(e, setProblems, setError)
      setBusy(false)
    }
  }

  const usernameField = (
    <TextField
      label="TAMU username or email"
      value={username}
      onChange={(event) => setUsername(event.target.value)}
      autoComplete="username"
      autoCapitalize="none"
      spellCheck={false}
      error={problems.username}
      required
      autoFocus
    />
  )

  return (
    <div className="space-y-5">
      <button
        type="button"
        onClick={() => onView('signin')}
        className="flex items-center gap-1.5 rounded text-sm font-semibold text-link underline-offset-4 hover:underline"
      >
        <ArrowLeft aria-hidden className="h-4 w-4" />
        Back to sign in
      </button>

      {view === 'forgot' ? (
        <form onSubmit={ask} className="space-y-5" noValidate>
          <p className="text-sm text-slate-700">
            An admin gives you a one-time reset code, by email or in person. Ask for one here, then enter it on the next
            screen with a new password.
          </p>
          {usernameField}
          {sent && <Alert tone="success">{sent}</Alert>}
          {error && <Alert tone="danger">{error}</Alert>}
          {sent ? (
            <Button variant="primary" className="h-10 w-full text-base" onClick={() => onView('reset')}>
              Enter my reset code
            </Button>
          ) : (
            <Button type="submit" variant="primary" className="h-10 w-full text-base" loading={busy}>
              Ask for a reset code
            </Button>
          )}
          {!sent && (
            <button
              type="button"
              onClick={() => onView('reset')}
              className="w-full rounded text-center text-sm font-semibold text-link underline-offset-4 hover:underline"
            >
              I already have a reset code
            </button>
          )}
        </form>
      ) : (
        <form onSubmit={reset} className="space-y-5" noValidate>
          <p className="text-sm text-slate-700">Enter the reset code an admin gave you and choose a new password.</p>
          {usernameField}
          <TextField
            label="Reset code"
            value={code}
            onChange={(event) => setCode(event.target.value)}
            autoComplete="one-time-code"
            autoCapitalize="characters"
            spellCheck={false}
            className="font-mono uppercase tracking-wider"
            hint="It works once, for three days."
            error={problems.code}
            required
          />
          <PasswordField
            label="New password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
            hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
            error={problems.new_password}
            required
          />
          <PasswordField
            label="Confirm new password"
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            autoComplete="new-password"
            error={problems.confirm_password}
            required
          />
          {error && <Alert tone="danger">{error}</Alert>}
          <Button type="submit" variant="primary" className="h-10 w-full text-base" loading={busy}>
            Set new password and sign in
          </Button>
        </form>
      )}
    </div>
  )
}
