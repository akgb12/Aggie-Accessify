import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api } from './api'
import { errorMessage } from './errors'
import type { FileVersion } from './types'

// A web page being edited in the app. What is typed is saved a moment after typing stops, or at
// once with Ctrl+S (⌘S on a Mac). Each save goes on top of the version the text came from, so a
// newer version saved meanwhile (by a run, or from Version history) is never overwritten.

export const AUTOSAVE_MS = 1000
const FLUSH_WAIT_MS = 15000

export type SaveStatus = 'loading' | 'saved' | 'unsaved' | 'saving' | 'failed' | 'replaced'

export interface PageSource {
  text: string
  status: SaveStatus
  // The version number the text was loaded from or last saved as
  version: number | null
  error: string | null
  setText: (text: string) => void
  save: () => Promise<boolean>
  // Waits for a save under way, then saves what is left; true when everything is saved
  flush: () => Promise<boolean>
  reload: () => void
}

// What the save status says, in words
export function saveStatusLabel(status: SaveStatus, version: number | null): string {
  switch (status) {
    case 'loading':
      return 'Opening…'
    case 'saving':
      return 'Saving…'
    case 'unsaved':
      return 'Unsaved changes'
    case 'failed':
      return 'Not saved'
    case 'replaced':
      return 'A newer version was saved'
    default:
      return version !== null ? `Saved as version ${version}` : 'Saved'
  }
}

// Whether a save shortcut was pressed: Ctrl+S, or ⌘S on a Mac
export function isSaveShortcut(event: Pick<KeyboardEvent, 'key' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey'>) {
  return (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 's'
}

export function usePageSource(
  projectId: string,
  path: string,
  currentVersion: number | null,
  onSaved: (version: FileVersion) => void,
): PageSource {
  const [text, setTextState] = useState('')
  const [status, setStatus] = useState<SaveStatus>('loading')
  const [version, setVersion] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loads, setLoads] = useState(0)
  // The latest values, read by saves already under way
  const latest = useRef('')
  const saved = useRef('')
  const base = useRef<string | null>(null)
  const known = useRef<number | null>(null)
  const busy = useRef(false)
  const again = useRef(false)
  const replaced = useRef(false)
  const savedCallback = useRef(onSaved)
  useEffect(() => {
    savedCallback.current = onSaved
  })

  // Loaded when opened, and again when asked (see reload below)
  useEffect(() => {
    let cancelled = false
    api
      .getSource(projectId, path)
      .then((source) => {
        if (cancelled) return
        latest.current = saved.current = source.text
        base.current = source.version_id
        known.current = source.number
        replaced.current = false
        setTextState(source.text)
        setVersion(source.number)
        setError(null)
        setStatus('saved')
      })
      .catch((e: unknown) => {
        if (cancelled) return
        setError(errorMessage(e))
        setStatus('failed')
      })
    return () => {
      cancelled = true
    }
  }, [projectId, path, loads])

  const save = useCallback(async (): Promise<boolean> => {
    if (busy.current) {
      // The save under way saves this too when it is done
      again.current = true
      return false
    }
    let ok = true
    busy.current = true
    try {
      do {
        again.current = false
        if (replaced.current || base.current === null) return false
        if (latest.current === saved.current) continue
        const sending = latest.current
        setStatus('saving')
        try {
          const result = await api.saveSource(projectId, path, sending, base.current)
          base.current = result.id
          saved.current = sending
          known.current = result.number
          setVersion(result.number)
          setError(null)
          setStatus(latest.current === sending ? 'saved' : 'unsaved')
          savedCallback.current(result)
          ok = true
        } catch (e) {
          ok = false
          if (e instanceof ApiError && e.status === 409) {
            replaced.current = true
            setStatus('replaced')
          } else {
            setError(errorMessage(e))
            setStatus('failed')
          }
          return false
        }
      } while (again.current)
    } finally {
      busy.current = false
    }
    return ok && latest.current === saved.current
  }, [projectId, path])

  const setText = useCallback((next: string) => {
    latest.current = next
    setTextState(next)
    if (!replaced.current) setStatus(next === saved.current ? 'saved' : 'unsaved')
  }, [])

  const reload = useCallback(() => {
    setStatus('loading')
    setLoads((count) => count + 1)
  }, [])

  // Saved a moment after typing stops
  useEffect(() => {
    if (status !== 'unsaved') return
    const timer = setTimeout(() => void save(), AUTOSAVE_MS)
    return () => clearTimeout(timer)
  }, [text, status, save])

  // Ctrl+S or ⌘S saves at once, in place of the browser saving the app's own page
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!isSaveShortcut(event)) return
      event.preventDefault()
      void save()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [save])

  // Leaving with changes not saved yet asks first
  useEffect(() => {
    function onLeave(event: BeforeUnloadEvent) {
      if (latest.current !== saved.current && !replaced.current) event.preventDefault()
    }
    window.addEventListener('beforeunload', onLeave)
    return () => window.removeEventListener('beforeunload', onLeave)
  }, [])

  // Switching to another file saves what was typed here
  useEffect(() => () => void save(), [save])

  // A newer version saved elsewhere is opened at once when nothing here is unsaved; otherwise
  // the person chooses, so nothing typed is lost without asking
  useEffect(() => {
    if (currentVersion === null || known.current === null || currentVersion === known.current) return
    if (busy.current) return
    if (latest.current === saved.current) reload()
    else {
      replaced.current = true
      setStatus('replaced')
    }
  }, [currentVersion, reload])

  const flush = useCallback(async (): Promise<boolean> => {
    for (let waited = 0; busy.current && waited < FLUSH_WAIT_MS; waited += 100) {
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    if (busy.current || replaced.current) return false
    return save()
  }, [save])

  return { text, status, version, error, setText, save, flush, reload }
}
