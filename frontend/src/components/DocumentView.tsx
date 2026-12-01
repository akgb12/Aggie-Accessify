import { FileText, ListTree } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/kit/tabs'
import { absoluteUrl, artifactUrl } from '../api'
import { documentSections, isHeading, kindLabel } from '../format'
import { usePersistentFlag } from '../hooks'
import { needsAttention, statusLabel } from '../status'
import type { Review, ReviewElement } from '../types'
import { cx } from './classes'
import StatusSwatch from './StatusSwatch'
import { Alert, Skeleton } from './ui'

// A document with no page pictures (notes, a web page), read the way it is written: from top to
// bottom, section by section, with every heading, paragraph, picture and table in order. The
// Preview tab shows the accessible version itself, as a browser shows it.
export default function DocumentView({
  review,
  runId,
  elementsById,
  selectedId,
  onSelect,
}: {
  review: Review
  runId: string
  elementsById: Map<string, ReviewElement>
  selectedId: string | null
  onSelect: (id: string) => void
}) {
  const [preview, setPreview] = usePersistentFlag('document.preview', false)
  const page = review.outputs.find((output) => /updated\.html?$/i.test(output.path)) ?? null
  const flagged = review.elements.filter((element) => needsAttention(element.status)).length
  const sectionCount = useMemo(() => documentSections(review).length, [review])

  return (
    <Tabs
      value={preview && page ? 'preview' : 'outline'}
      onValueChange={(value) => setPreview(value === 'preview')}
      className="flex h-full min-h-0 flex-col gap-0"
    >
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-slate-200 px-3 py-2">
        <TabsList aria-label="Show the document as" className="h-9 rounded-md p-1">
          <TabsTrigger value="outline" className={TAB}>
            <ListTree aria-hidden />
            Outline
          </TabsTrigger>
          {page && (
            <TabsTrigger value="preview" className={TAB}>
              <FileText aria-hidden />
              Preview
            </TabsTrigger>
          )}
        </TabsList>
        <p className="ml-auto text-sm text-slate-600">
          {sectionCount} {sectionCount === 1 ? 'section' : 'sections'} ·{' '}
          {flagged === 0 ? 'nothing to review' : `${flagged} to review`}
        </p>
      </div>
      <TabsContent value="outline" className="min-h-0 flex-1">
        <Outline review={review} elementsById={elementsById} selectedId={selectedId} onSelect={onSelect} />
      </TabsContent>
      {page && (
        <TabsContent value="preview" className="min-h-0 flex-1">
          {preview && <Preview runId={runId} path={page.path} />}
        </TabsContent>
      )}
    </Tabs>
  )
}

const TAB =
  'rounded-sm px-3 font-semibold text-slate-600 data-[state=active]:text-slate-900 data-[state=active]:shadow-none data-[state=active]:ring-1 data-[state=active]:ring-slate-300'

function Outline({
  review,
  selectedId,
  onSelect,
}: {
  review: Review
  elementsById: Map<string, ReviewElement>
  selectedId: string | null
  onSelect: (id: string) => void
}) {
  const scroller = useRef<HTMLDivElement>(null)
  // A paragraph with no words only holds a picture, which is listed itself
  const sections = useMemo(
    () =>
      documentSections(review).map((section) => ({
        ...section,
        elements: section.elements.filter(
          (element) => element !== section.heading && (element.type === 'figure' || element.text || element.alt),
        ),
      })),
    [review],
  )

  // The selected element is brought into view, wherever it was chosen from
  useEffect(() => {
    if (!selectedId) return
    scroller.current
      ?.querySelector<HTMLElement>(`[data-element="${CSS.escape(selectedId)}"]`)
      ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [selectedId])

  return (
    <div ref={scroller} className="h-full overflow-auto bg-slate-50 px-4 py-6 sm:px-8">
      <div className="mx-auto max-w-3xl space-y-6">
        {sections.map((section) => (
          <section key={section.key} aria-label={section.name} className="overflow-hidden rounded-lg border border-slate-200 bg-background">
            {section.heading ? (
              <Item element={section.heading} selected={section.heading.id === selectedId} onSelect={onSelect} header />
            ) : (
              <h2 className="border-b border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-900">{section.name}</h2>
            )}
            {section.elements.length > 0 && (
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {section.elements.map((element) => (
                  <li key={element.id}>
                    <Item element={element} selected={element.id === selectedId} onSelect={onSelect} />
                  </li>
                ))}
              </ul>
            )}
          </section>
        ))}
      </div>
    </div>
  )
}

function Item({
  element,
  selected,
  onSelect,
  header = false,
}: {
  element: ReviewElement
  selected: boolean
  onSelect: (id: string) => void
  // The heading that opens a section, shown as the section's title
  header?: boolean
}) {
  const kind = kindLabel(element)
  const figure = element.type === 'figure'
  const heading = isHeading(element)
  const flagged = needsAttention(element.status)
  const content = (
    <>
      <span className="mt-1">
        <StatusSwatch status={element.status} size={14} />
      </span>
      {figure && element.image_url && (
        <img
          src={absoluteUrl(element.image_url)}
          alt=""
          className="h-20 w-28 shrink-0 rounded-md border border-slate-200 bg-white object-contain"
        />
      )}
      <span className="min-w-0 flex-1">
        <span className="block text-xs text-slate-600">
          {kind}
          {flagged && <span className="font-semibold"> · {statusLabel(element.status, element.type)}</span>}
        </span>
        {figure ? (
          <span className="mt-0.5 block text-sm text-slate-900">
            {element.alt === '' ? (
              <span className="text-slate-600">Decoration, so screen readers pass over it</span>
            ) : (
              element.alt || <span className="text-slate-600">No description yet</span>
            )}
          </span>
        ) : (
          <span
            className={cx(
              'mt-0.5 block text-slate-900',
              heading ? 'text-base font-semibold' : 'line-clamp-3 text-sm',
            )}
          >
            {element.text || element.alt}
          </span>
        )}
      </span>
    </>
  )
  const classes = cx(
    'flex w-full gap-3 px-4 py-2.5 text-left transition-colors',
    selected ? 'bg-brand-50 ring-1 ring-inset ring-ring' : 'hover:bg-slate-50',
  )
  if (header) {
    // The section's own heading is its title in the outline, and can be selected too
    return (
      <h2 className="m-0">
        <button type="button" data-element={element.id} onClick={() => onSelect(element.id)} aria-pressed={selected} className={classes}>
          {content}
        </button>
      </h2>
    )
  }
  return (
    <button type="button" data-element={element.id} onClick={() => onSelect(element.id)} aria-pressed={selected} className={classes}>
      {content}
    </button>
  )
}

// The accessible version as a browser shows it. Scripts in it never run here, and it cannot
// reach the app: it is shown from its text in a sandboxed frame.
function Preview({ runId, path }: { runId: string; path: string }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let cancelled = false
    fetch(artifactUrl(runId, path), { credentials: 'include' })
      .then(async (response) => {
        if (!response.ok) throw new Error(`The preview could not be loaded (${response.status}).`)
        const body = await response.text()
        if (!cancelled) setText(body)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'The preview could not be loaded.')
      })
    return () => {
      cancelled = true
    }
  }, [runId, path])
  if (error) {
    return (
      <div className="p-4">
        <Alert tone="danger">{error}</Alert>
      </div>
    )
  }
  if (text === null) {
    return (
      <div className="space-y-2 p-4">
        <Skeleton className="h-6 w-1/2" />
        <Skeleton className="h-4 w-3/4" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    )
  }
  return (
    <div className="flex h-full flex-col">
      <iframe title="Preview of the accessible version" sandbox="" srcDoc={text} className="min-h-0 w-full flex-1 border-0 bg-white" />
      <p className="shrink-0 border-t border-slate-200 bg-background px-3 py-1.5 text-xs text-slate-600">
        The accessible version, as a browser shows it. Scripts do not run here, and pictures saved beside the file are
        not shown.
      </p>
    </div>
  )
}
