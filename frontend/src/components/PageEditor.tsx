import { Code2, Eye, Save } from 'lucide-react'
import { useMemo, useRef } from 'react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/kit/tabs'
import { usePersistentFlag } from '../hooks'
import { saveStatusLabel } from '../pageSource'
import type { PageSource } from '../pageSource'
import { cx } from './classes'
import { Alert, Button, Skeleton } from './ui'

const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)
const SHORTCUT = IS_MAC ? '⌘S' : 'Ctrl+S'

// A web page in the app: its HTML to edit, or a preview of how it shows in a browser. Changes
// are saved as they are made; the preview runs no scripts, as the page was checked.
export default function PageEditor({ path, source }: { path: string; source: PageSource }) {
  const [preview, setPreview] = usePersistentFlag('page.preview', false)
  const name = path.split('/').pop() ?? path
  const { status } = source

  return (
    <Tabs
      value={preview ? 'preview' : 'code'}
      onValueChange={(value) => setPreview(value === 'preview')}
      className="flex h-full min-h-0 flex-col gap-0"
    >
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-slate-200 px-3 py-2">
        <TabsList aria-label="Show the page as" className="h-9 rounded-md p-1">
          <TabsTrigger value="code" className="rounded-sm px-3 font-semibold text-slate-600 data-[state=active]:text-slate-900 data-[state=active]:shadow-none data-[state=active]:ring-1 data-[state=active]:ring-slate-300">
            <Code2 aria-hidden />
            HTML
          </TabsTrigger>
          <TabsTrigger value="preview" className="rounded-sm px-3 font-semibold text-slate-600 data-[state=active]:text-slate-900 data-[state=active]:shadow-none data-[state=active]:ring-1 data-[state=active]:ring-slate-300">
            <Eye aria-hidden />
            Preview
          </TabsTrigger>
        </TabsList>
        <p role="status" aria-live="polite" className={cx('ml-auto text-sm', status === 'failed' || status === 'replaced' ? 'font-semibold text-warning' : 'text-slate-600')}>
          {saveStatusLabel(status, source.version)}
        </p>
        <Button
          size="sm"
          onClick={() => void source.save()}
          disabled={status !== 'unsaved' && status !== 'failed'}
          loading={status === 'saving'}
          icon={<Save aria-hidden className="h-4 w-4" />}
          title={`Save (${SHORTCUT})`}
        >
          Save <span className="font-normal text-slate-600">{SHORTCUT}</span>
        </Button>
      </div>

      {status === 'replaced' && (
        <div className="shrink-0 px-3 pt-3">
          <Alert
            tone="warning"
            title="A newer version of this page was saved"
            action={
              <Button size="sm" onClick={source.reload}>
                Open the newest version
              </Button>
            }
          >
            A run or Version history saved it while you were editing, so your last changes here were not saved
            over it. Copy anything you want to keep, then open the newest version.
          </Alert>
        </div>
      )}
      {status === 'failed' && source.error && (
        <div className="shrink-0 px-3 pt-3">
          <Alert tone="danger" title="Your changes are not saved yet">
            {source.error} They are still here; press Save to try again.
          </Alert>
        </div>
      )}

      <TabsContent
        value="code"
        forceMount
        className="min-h-0 flex-1 data-[state=inactive]:hidden"
      >
        {status === 'loading' ? (
          <div className="space-y-2 p-4">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-4 w-3/5" />
          </div>
        ) : (
          <CodeArea name={name} text={source.text} onChange={source.setText} />
        )}
      </TabsContent>
      <TabsContent value="preview" className="min-h-0 flex-1 bg-white">
        {preview && (
          <div className="flex h-full flex-col">
            <iframe
              title={`Preview of ${name}`}
              sandbox=""
              srcDoc={source.text}
              className="min-h-0 w-full flex-1 border-0 bg-white"
            />
            <p className="shrink-0 border-t border-slate-200 bg-background px-3 py-1.5 text-xs text-slate-600">
              Scripts do not run in the preview, and pictures saved beside the page are not shown.
            </p>
          </div>
        )}
      </TabsContent>
    </Tabs>
  )
}

// The HTML with line numbers beside it. Tab moves on to the next control, as everywhere else,
// so the editor never traps the keyboard.
function CodeArea({ name, text, onChange }: { name: string; text: string; onChange: (text: string) => void }) {
  const gutter = useRef<HTMLPreElement>(null)
  const lines = useMemo(() => {
    const count = text.split('\n').length
    return Array.from({ length: count }, (_, index) => index + 1).join('\n')
  }, [text])
  return (
    <div className="flex h-full min-h-0 font-mono text-sm leading-6">
      <pre
        ref={gutter}
        aria-hidden
        className="m-0 shrink-0 select-none overflow-hidden border-r border-slate-200 bg-slate-50 px-3 py-3 text-right text-slate-500 tabular-nums"
      >
        {lines}
      </pre>
      <textarea
        aria-label={`HTML of ${name}`}
        value={text}
        onChange={(event) => onChange(event.target.value)}
        onScroll={(event) => {
          if (gutter.current) gutter.current.scrollTop = event.currentTarget.scrollTop
        }}
        wrap="off"
        spellCheck={false}
        autoCapitalize="off"
        autoComplete="off"
        autoCorrect="off"
        className="h-full min-w-0 flex-1 resize-none bg-background px-3 py-3 text-slate-900 outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
      />
    </div>
  )
}
