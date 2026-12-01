import { FilePen, History, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { editorPath } from '../editorState'
import { containerTitle, materialOf } from '../format'
import { usePersistentFlag } from '../hooks'
import { needsAttention, statusGroup } from '../status'
import type { ElementStatus, Review, ReviewElement, ReviewIssue, Run } from '../types'
import type { WorkspaceData } from '../workspace'
import DocumentView from './DocumentView'
import ElementList from './ElementList'
import EditorFrame from './EditorFrame'
import Inspector from './Inspector'
import PageThumbnails from './PageThumbnails'
import PageViewer from './PageViewer'
import ReviewSidebar from './ReviewSidebar'
import SlideOutline from './SlideOutline'
import ReviewToolbar from './ReviewToolbar'
import TranslateMenu from './TranslateMenu'
import { buttonClasses } from './classes'
import { Alert } from './ui'
import VersionHistory from './VersionHistory'
import { versionNotice } from '../versions'

const DEFAULT_HIDDEN: ElementStatus = 'done'

// Pages where an element can actually be seen, which for step-by-step slides is fewer than the pages it spans
const shownPages = (element: ReviewElement): number[] => element.visible_pages ?? element.pages

interface Props {
  run: Run
  review: Review
  projectName: string
  workspace: WorkspaceData
  files: ReactNode
  onStarted: (run: Run) => void
}

export default function ReviewView({ run, review, projectName, workspace, files, onStarted }: Props) {
  const [pageNumber, setPageNumber] = useState(1)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [leftOpen, setLeftOpen] = usePersistentFlag('review.left', true)
  const [rightOpen, setRightOpen] = usePersistentFlag('review.right', true)
  const [noticeOpen, setNoticeOpen] = useState(true)
  const [history, setHistory] = useState(false)
  const notice = versionNotice(run)
  const fileVersion = workspace.project?.files.find((item) => item.path === run.main_file)?.version ?? null
  const [visible, setVisible] = useState<Set<ElementStatus>>(() => {
    const all = new Set<ElementStatus>()
    for (const element of review.elements) all.add(statusGroup(element.status))
    all.delete(DEFAULT_HIDDEN)
    return all
  })

  const elementsById = useMemo(() => {
    const map = new Map<string, ReviewElement>()
    for (const element of review.elements) map.set(element.id, element)
    return map
  }, [review])

  const slideTitles = useMemo(() => {
    const titles = new Map<string, string>()
    for (const container of review.containers) {
      const title = containerTitle(container, elementsById)
      if (title) titles.set(container.id, title)
    }
    return titles
  }, [review, elementsById])

  const counts = useMemo(() => {
    const result: Partial<Record<ElementStatus, number>> = {}
    for (const element of review.elements) {
      const group = statusGroup(element.status)
      result[group] = (result[group] ?? 0) + 1
    }
    return result
  }, [review])

  const flaggedPages = useMemo(() => {
    const pages = new Set<number>()
    for (const element of review.elements) {
      if (needsAttention(element.status)) shownPages(element).forEach((page) => pages.add(page))
    }
    return pages
  }, [review])

  const attentionCount = review.elements.filter((element) => needsAttention(element.status)).length
  const material = materialOf(review)
  // A document without page pictures (notes, a web page) is read whole, not a page at a time
  const wholeDocument = material === 'document' && review.pages.length === 0
  const unit = material === 'slides' ? 'Slide' : 'Page'
  const pageElements = review.elements.filter(
    (element) => shownPages(element).includes(pageNumber) && visible.has(statusGroup(element.status)),
  )
  const flaggedOnPage = review.elements.filter(
    (element) => (wholeDocument || shownPages(element).includes(pageNumber)) && needsAttention(element.status),
  )
  // Every element of the current slide, in reading order, whatever the status filter says
  const slideElements = (review.containers[pageNumber - 1]?.element_ids ?? [])
    .map((id) => elementsById.get(id))
    .filter((element): element is ReviewElement => element !== undefined)
  const selected = selectedId ? (elementsById.get(selectedId) ?? null) : null

  function toggle(status: ElementStatus) {
    setVisible((current) => {
      const next = new Set(current)
      if (next.has(status)) next.delete(status)
      else next.add(status)
      return next
    })
  }

  function select(id: string) {
    setSelectedId(id)
    const element = elementsById.get(id)
    if (!element) return
    // Unmapped elements fall back to the first page of their slide
    const container = review.containers.find((item) => item.id === id.split('/')[0])
    const pages = shownPages(element).length > 0 ? shownPages(element) : (container?.rendered_pages ?? [])
    if (pages.length > 0 && !pages.includes(pageNumber)) setPageNumber(pages[0])
    // A selected element should always be visible on the slide
    const group = statusGroup(element.status)
    setVisible((current) => (current.has(group) ? current : new Set(current).add(group)))
  }

  function openIssue(issue: ReviewIssue) {
    if (issue.element_id) {
      select(issue.element_id)
      return
    }
    const page = issue.details?.page
    if (typeof page === 'number') setPageNumber(page)
  }

  return (
    <EditorFrame
      toolbar={
        <ReviewToolbar
          run={run}
          projectName={projectName}
          renderEngine={review.render_engine}
          layoutReview={review.layout_review ?? null}
          outputs={review.outputs}
          updatingOutputs={review.refreshing === true}
          attentionCount={attentionCount}
          leftOpen={leftOpen}
          rightOpen={rightOpen}
          onToggleLeft={() => setLeftOpen(!leftOpen)}
          onToggleRight={() => setRightOpen(!rightOpen)}
          translateSlot={
            <>
              {review.source_format === 'html' && (
                <Link to={editorPath(run.project_id, run.main_file)} className={buttonClasses('secondary', 'md')}>
                  <FilePen aria-hidden className="h-4 w-4" />
                  Edit page
                </Link>
              )}
              <TranslateMenu
                projectId={run.project_id}
                file={run.main_file}
                runs={workspace.runs}
                version={fileVersion}
                onStarted={onStarted}
              />
            </>
          }
        />
      }
      left={
        leftOpen ? (
          <ReviewSidebar
            review={review}
            elementsById={elementsById}
            slideTitles={slideTitles}
            onOpenIssue={openIssue}
            files={files}
            elements={
              <ElementList
                review={review}
                elementsById={elementsById}
                counts={counts}
                visible={visible}
                pageNumber={pageNumber}
                selectedId={selectedId}
                onToggleStatus={toggle}
                onShowAll={() => setVisible(new Set(Object.keys(counts) as ElementStatus[]))}
                onSelect={select}
              />
            }
            pages={
              review.pages.length > 0 ? (
                <PageThumbnails
                  pages={review.pages}
                  pageNumber={pageNumber}
                  flaggedPages={flaggedPages}
                  unit={unit}
                  onPage={setPageNumber}
                />
              ) : null
            }
          />
        ) : null
      }
      center={
        <div className="flex h-full min-h-0 flex-col">
          {notice && noticeOpen && (
            <div className="shrink-0 px-4 pt-3">
              <Alert
                tone={notice.tone}
                action={
                  <span className="flex shrink-0 items-start gap-1">
                    <button
                      type="button"
                      onClick={() => setHistory(true)}
                      className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1 font-semibold underline underline-offset-4 hover:bg-background/60"
                    >
                      <History aria-hidden className="h-4 w-4" />
                      Version history
                    </button>
                    <button
                      type="button"
                      onClick={() => setNoticeOpen(false)}
                      aria-label="Dismiss"
                      className="flex h-7 w-7 items-center justify-center rounded-md hover:bg-background/60"
                    >
                      <X aria-hidden className="h-4 w-4" />
                    </button>
                  </span>
                }
              >
                {notice.text}
              </Alert>
            </div>
          )}
          <div className="min-h-0 flex-1">
            {wholeDocument ? (
              <DocumentView
                review={review}
                runId={run.id}
                elementsById={elementsById}
                selectedId={selectedId}
                onSelect={select}
              />
            ) : review.pages.length > 0 ? (
              <PageViewer
                pages={review.pages}
                pageNumber={pageNumber}
                elements={pageElements}
                selectedId={selectedId}
                unit={unit}
                onSelect={select}
                onPage={setPageNumber}
              />
            ) : (
              <SlideOutline
                slideCount={review.containers.length}
                slideNumber={pageNumber}
                title={slideTitles.get(review.containers[pageNumber - 1]?.id ?? '') ?? null}
                elements={slideElements}
                selectedId={selectedId}
                onSelect={select}
                onSlide={setPageNumber}
              />
            )}
          </div>
          {history && (
            <VersionHistory
              projectId={run.project_id}
              path={run.main_file}
              onClose={() => setHistory(false)}
              onChanged={workspace.reload}
            />
          )}
        </div>
      }
      right={
        rightOpen ? (
          <Inspector
            element={selected}
            place={wholeDocument ? 'This document' : `${unit} ${pageNumber}`}
            flagged={flaggedOnPage}
            onSelect={select}
          />
        ) : null
      }
    />
  )
}
