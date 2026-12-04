import { describe, expect, it } from 'vitest'
import { MAX_FILE_BYTES, uploadEach, ZIP_ALONE, type UploadProgress } from './uploads'

function files(...names: string[]): File[] {
  return names.map((name) => new File(['x'], name))
}

describe('uploadEach', () => {
  it('sends every file once, a few at a time, and counts each as it finishes', async () => {
    let inFlight = 0
    let most = 0
    const sent: string[] = []
    const progress: UploadProgress[] = []

    await uploadEach(
      files('a.pptx', 'b.pptx', 'c.pptx', 'd.pptx', 'e.pptx'),
      async (file) => {
        inFlight += 1
        most = Math.max(most, inFlight)
        await new Promise((resolve) => setTimeout(resolve, 5))
        sent.push(file.name)
        inFlight -= 1
      },
      (step) => progress.push(step),
      2,
    )

    expect([...sent].sort()).toEqual(['a.pptx', 'b.pptx', 'c.pptx', 'd.pptx', 'e.pptx'])
    expect(most).toBe(2)
    expect(progress.map((step) => step.done)).toEqual([0, 1, 2, 3, 4, 5])
    expect(progress.every((step) => step.total === 5)).toBe(true)
  })

  it('starts no more files after one fails', async () => {
    const sent: string[] = []
    const upload = uploadEach(
      files('a.pdf', 'b.pdf', 'c.pdf', 'd.pdf'),
      async (file) => {
        sent.push(file.name)
        if (file.name === 'a.pdf') throw new Error('Upload failed')
      },
      undefined,
      1,
    )

    await expect(upload).rejects.toThrow('Upload failed')
    expect(sent).toEqual(['a.pdf'])
  })

  it('refuses a zip among other files before sending anything', async () => {
    const sent: string[] = []
    const upload = uploadEach(files('project.zip', 'notes.md'), async (file) => {
      sent.push(file.name)
    })

    await expect(upload).rejects.toThrow(ZIP_ALONE)
    expect(sent).toEqual([])
  })

  it('refuses a file over the size limit before sending anything', async () => {
    const sent: string[] = []
    const big = new File(['x'], 'lecture.pptx')
    Object.defineProperty(big, 'size', { value: MAX_FILE_BYTES + 1 })
    const upload = uploadEach([...files('notes.md'), big], async (file) => {
      sent.push(file.name)
    })

    await expect(upload).rejects.toThrow('lecture.pptx is over 100 MB')
    expect(sent).toEqual([])
  })
})
