import { FileText, History, MousePointerClick, Presentation, Square } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { editorPath, whyNoTargets } from '../editorState'
import { errorMessage } from '../errors'
import { formatDuration, materialName, relativeTime } from '../format'
import { progressTitle, queueNote, wasStopped } from '../runProgress'
import { isFinished } from '../status'
import type { Project, Run } from '../types'
import TranslateForm from './TranslateForm'
import { Alert, Button, EmptyState, RunStatusBadge, Spinner } from './ui'
import VersionHistory from './VersionHistory'

function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return <>{formatDuration(now - new Date(since).getTime())}</>
}

// Stopping a waiting run takes it out of the queue; a working one finishes with what it has
function StopRun({ run }: { run: Run }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (run.stop_requested) return null
  async function stop() {
    setBusy(true)
    setError(null)
    try {
      await api.stopRun(run.id)
    } catch (e) {
      setError(errorMessage(e))
      setBusy(false)
    }
    // The page shows the run stopping when it next checks on it
  }
  return (
    <div className="mt-5">
      <Button size="sm" icon={<Square aria-hidden className="h-4 w-4" />} loading={busy} onClick={() => void stop()}>
        {run.status === 'queued' ? 'Stop, do not start it' : 'Stop and keep what is done'}
      </Button>
      {error && <p className="mt-2 text-sm text-danger">{error}</p>}
    </div>
  )
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center overflow-auto bg-slate-50 p-6">
      <div className="w-full max-w-lg">{children}</div>
    </div>
  )
}

interface Props {
  project: Project
  targets: string[]
  file: string | null
  run: Run | null
  loadError: string | null
  onStarted: (run: Run) => void
  onVersionsChanged: () => void
}

// Everything the editor can show other than a finished translation
export default function EditorMain({ project, targets, file, run, loadError, onStarted, onVersionsChanged }: Props) {
  const [history, setHistory] = useState(false)
  const noTargets = whyNoTargets(project.files, targets)
  if (noTargets === 'no_tex') {
    return (
      <Centered>
        <EmptyState icon={<FileText aria-hidden className="h-6 w-6" />} title="Nothing to make accessible yet">
          No course materials were found. Use Add files on the left to add a PDF, a PowerPoint (.pptx) deck, a Word
          (.docx) document, a web page (.html), notes (.md or .txt) or the LaTeX source of your Beamer slides.
        </EmptyState>
      </Centered>
    )
  }
  if (noTargets === 'no_beamer') {
    return (
      <Centered>
        <EmptyState icon={<Presentation aria-hidden className="h-6 w-6" />} title="No Beamer presentation found">
          None of the .tex files is a Beamer presentation, which needs the beamer document class and a document
          body. Add the right file with Add files on the left.
        </EmptyState>
      </Centered>
    )
  }

  if (!file) {
    return (
      <Centered>
        <EmptyState icon={<MousePointerClick aria-hidden className="h-6 w-6" />} title="Choose a file">
          Select a file in the list on the left to make it accessible or to review its last run.
        </EmptyState>
      </Centered>
    )
  }

  if (run && !isFinished(run.status)) {
    const note = queueNote(run)
    return (
      <Centered>
        <div className="text-center">
          <div role="status" aria-live="polite">
            <Spinner className="mx-auto h-8 w-8 text-link" />
            <p className="mt-4 text-lg font-semibold text-slate-900">{progressTitle(run, materialName(file))}</p>
            {note && <p className="mt-1 text-sm font-medium text-slate-800">{note}</p>}
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Describing figures, fixing headings, titles and reading order, and checking that nothing visible changed.
            Large files take a few minutes. You can leave this page and come back.
          </p>
          <div className="mx-auto mt-5 h-1.5 w-64 overflow-hidden rounded-full bg-slate-200">
            <div className="animate-indeterminate h-full w-1/4 rounded-full bg-brand-800" />
          </div>
          <p className="mt-3 text-sm text-slate-600">
            <span className="capitalize">{run.effort}</span> effort · <Elapsed since={run.started_at ?? run.created_at} />{' '}
            {run.status === 'queued' ? 'waiting' : 'elapsed'}
          </p>
          <StopRun run={run} />
        </div>
      </Centered>
    )
  }

  const current = project.files.find((item) => item.path === file)
  let notice: ReactNode = null
  if (loadError) {
    notice = (
      <Alert tone="danger" title="This run could not be loaded">
        {loadError}
      </Alert>
    )
  } else if (run?.status === 'failed' && wasStopped(run)) {
    notice = (
      <Alert tone="info" title="You stopped the last run">
        It was stopped before it started, so nothing was changed or spent. Start it again whenever you like.
      </Alert>
    )
  } else if (run?.status === 'failed') {
    notice = (
      <Alert tone="danger" title="The last run failed">
        {run.error_message || 'It stopped unexpectedly. Try again, and contact the team if it fails again.'}
      </Alert>
    )
  } else if (run?.status === 'blocked') {
    notice = (
      <Alert tone="warning" title="Some files are needed first">
        Reason: {run.stop_reason.replace(/_/g, ' ') || 'the first checks did not pass'}. If files are missing, add
        them with Add files on the left, then start again.
      </Alert>
    )
  }

  return (
    <Centered>
      <div className="space-y-5 rounded-lg border border-slate-200 bg-background p-6">
        <div>
          <h2 className="truncate text-xl font-semibold text-slate-900" title={file}>
            {file.split('/').pop()}
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            {run ? (
              <span className="inline-flex items-center gap-2">
                <RunStatusBadge status={run.status} stopReason={run.stop_reason} /> Last run {relativeTime(run.created_at)}
              </span>
            ) : (
              'Not made accessible yet. Choose an effort, then start.'
            )}
          </p>
        </div>
        {notice}
        {current?.version && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-slate-50 px-3 py-2 text-sm">
            <span className="text-slate-700">
              Version {current.version}
              {current.versions > 1 ? ` of ${current.versions}` : ''}
            </span>
            <button
              type="button"
              onClick={() => setHistory(true)}
              className="inline-flex items-center gap-1.5 font-semibold text-link underline underline-offset-4"
            >
              <History aria-hidden className="h-4 w-4" />
              Version history
            </button>
          </div>
        )}
        <TranslateForm projectId={project.id} file={file} version={current?.version ?? null} onStarted={onStarted} />
        {run && run.status === 'succeeded' && (
          <Link
            to={editorPath(project.id, file, run.id)}
            className="block text-center text-sm font-semibold text-link underline underline-offset-4"
          >
            Open the last finished run
          </Link>
        )}
      </div>
      {history && (
        <VersionHistory
          projectId={project.id}
          path={file}
          onClose={() => setHistory(false)}
          onChanged={onVersionsChanged}
        />
      )}
    </Centered>
  )
}
