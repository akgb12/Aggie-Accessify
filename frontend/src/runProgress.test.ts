import { describe, expect, it } from 'vitest'
import { progressTitle, queueNote, wasStopped } from './runProgress'

const waiting = { status: 'queued' as const, stop_requested: false }

describe('a run in progress', () => {
  it('says where a waiting run is in the queue', () => {
    expect(queueNote({ ...waiting, queue_position: 0 })).toMatch(/^Next to start/)
    expect(queueNote({ ...waiting, queue_position: 1 })).toMatch(/^1 file is ahead/)
    expect(queueNote({ ...waiting, queue_position: 4 })).toMatch(/^4 files are ahead/)
    expect(progressTitle(waiting, 'the deck')).toBe('Waiting to start')
  })

  it('says a working run is stopping once asked', () => {
    const stopping = { status: 'running' as const, queue_position: null, stop_requested: true }
    expect(progressTitle(stopping, 'the deck')).toBe('Stopping')
    expect(queueNote(stopping)).toMatch(/kept/)
    const working = { ...stopping, stop_requested: false }
    expect(progressTitle(working, 'the deck')).toBe('Making the deck accessible')
    expect(queueNote(working)).toBeNull()
  })

  it('knows a stopped run from a failed one', () => {
    expect(wasStopped({ stop_reason: 'stopped' })).toBe(true)
    expect(wasStopped({ stop_reason: '' })).toBe(false)
  })
})
