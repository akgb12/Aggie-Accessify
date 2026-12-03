import type { ReactNode } from 'react'
import { usePersistentFlag } from '../hooks'
import { usePageSource } from '../pageSource'
import type { Project, Run } from '../types'
import EditorFrame from './EditorFrame'
import EditorToolbar, { PanelToggle } from './EditorToolbar'
import PageEditor from './PageEditor'
import PagePanel from './PagePanel'
import { PanelRight } from 'lucide-react'

interface Props {
  project: Project
  file: string
  lastRun: Run | null
  files: ReactNode
  onStarted: (run: Run) => void
  onVersionsChanged: () => void
}

// A web page open in the editor: its HTML or a preview in the middle, the project's files on
// the left, and making it accessible on the right
export default function PageWorkspace({ project, file, lastRun, files, onStarted, onVersionsChanged }: Props) {
  const [leftOpen, setLeftOpen] = usePersistentFlag('review.left', true)
  const [rightOpen, setRightOpen] = usePersistentFlag('page.right', true)
  const current = project.files.find((item) => item.path === file)
  const source = usePageSource(project.id, file, current?.version ?? null, (version) => {
    // A save that made a new version shows in the file list and version history
    if (version.number !== current?.version) onVersionsChanged()
  })
  return (
    <EditorFrame
      toolbar={
        <EditorToolbar
          projectName={project.name}
          file={file}
          leftOpen={leftOpen}
          onToggleLeft={() => setLeftOpen(!leftOpen)}
        >
          <PanelToggle label="Show or hide the accessibility panel" pressed={rightOpen} onClick={() => setRightOpen(!rightOpen)}>
            <PanelRight aria-hidden className="h-4 w-4" />
          </PanelToggle>
        </EditorToolbar>
      }
      left={leftOpen ? files : null}
      center={<PageEditor path={file} source={source} />}
      right={
        rightOpen ? (
          <PagePanel
            projectId={project.id}
            file={file}
            current={current}
            lastRun={lastRun}
            beforeStart={source.flush}
            onStarted={onStarted}
            onVersionsChanged={onVersionsChanged}
          />
        ) : null
      }
    />
  )
}
