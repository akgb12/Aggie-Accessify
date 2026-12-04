import { History } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { editorPath } from '../editorState'
import { relativeTime } from '../format'
import type { ProjectFile, Run } from '../types'
import TranslateForm from './TranslateForm'
import { Alert, RunStatusBadge } from './ui'
import VersionHistory from './VersionHistory'

interface Props {
  projectId: string
  file: string
  current: ProjectFile | undefined
  lastRun: Run | null
  beforeStart: () => Promise<boolean>
  onStarted: (run: Run) => void
  onVersionsChanged: () => void
}

// Beside a page being edited: making it accessible, the last run, and its saved versions
export default function PagePanel({
  projectId,
  file,
  current,
  lastRun,
  beforeStart,
  onStarted,
  onVersionsChanged,
}: Props) {
  const [history, setHistory] = useState(false)
  return (
    <div className="space-y-5 p-4">
      <div>
        <h2 className="text-base font-semibold text-slate-900">Make this page accessible</h2>
        <p className="mt-1 text-sm text-slate-600">
          {lastRun ? (
            <span className="inline-flex flex-wrap items-center gap-2">
              <RunStatusBadge status={lastRun.status} stopReason={lastRun.stop_reason} /> Last run {relativeTime(lastRun.created_at)}
            </span>
          ) : (
            'Not made accessible yet. Your edits are saved first, then the run starts from them.'
          )}
        </p>
      </div>
      {lastRun?.status === 'failed' && (
        <Alert tone="danger" title="The last run failed">
          {lastRun.error_message || 'It stopped unexpectedly. Try again, and contact the team if it fails again.'}
        </Alert>
      )}
      {lastRun?.status === 'blocked' && (
        <Alert tone="warning" title="The last run could not start">
          Reason: {lastRun.stop_reason.replace(/_/g, ' ') || 'the first checks did not pass'}.
        </Alert>
      )}
      {lastRun?.status === 'succeeded' && (
        <Link
          to={editorPath(projectId, file, lastRun.id)}
          className="block text-sm font-semibold text-link underline underline-offset-4"
        >
          Review the last run
        </Link>
      )}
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
      <TranslateForm
        projectId={projectId}
        file={file}
        version={current?.version ?? null}
        beforeStart={beforeStart}
        onStarted={onStarted}
        compact
      />
      {history && (
        <VersionHistory
          projectId={projectId}
          path={file}
          onClose={() => setHistory(false)}
          onChanged={onVersionsChanged}
        />
      )}
    </div>
  )
}
