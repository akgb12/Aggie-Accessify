import type { Run } from './types'

// What the page says about a run that has not finished, in the person's terms: where it is in
// the queue everyone shares, or what it is doing
export function progressTitle(run: Pick<Run, 'status' | 'stop_requested'>, material: string): string {
  if (run.status === 'queued') return 'Waiting to start'
  if (run.stop_requested) return 'Stopping'
  return `Making ${material} accessible`
}

export function queueNote(run: Pick<Run, 'status' | 'queue_position' | 'stop_requested'>): string | null {
  if (run.status === 'running' && run.stop_requested) {
    return 'Finishing what it was working on. Everything done so far is kept.'
  }
  if (run.status !== 'queued' || run.queue_position === null) return null
  if (run.queue_position === 0) return 'Next to start. Other files are being worked on right now.'
  const files = run.queue_position === 1 ? '1 file is' : `${run.queue_position} files are`
  return `${files} ahead of this one. Files from different people take turns, so a large batch does not hold anyone up for long.`
}

// The notice for a run someone stopped
export function wasStopped(run: Pick<Run, 'stop_reason'>): boolean {
  return run.stop_reason === 'stopped'
}
