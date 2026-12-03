export type UploadProgress = { done: number; total: number }

// Files go up a few at a time, each in its own request: a large batch shows its progress,
// finishes sooner than one long request, and no request grows past the size limit in front of
// the server
export const UPLOADS_AT_ONCE = 3

export const ZIP_ALONE = 'A zip archive must be uploaded by itself'

export async function uploadEach<T>(
  files: File[],
  send: (file: File) => Promise<T>,
  onProgress?: (progress: UploadProgress) => void,
  atOnce = UPLOADS_AT_ONCE,
): Promise<T | undefined> {
  // The server unpacks a zip sent alone, so one among other files is refused here, as the
  // server refuses it in a single upload
  if (files.length > 1 && files.some((file) => file.name.toLowerCase().endsWith('.zip'))) {
    throw new Error(ZIP_ALONE)
  }
  const total = files.length
  let next = 0
  let done = 0
  let failed = false
  let last: T | undefined
  onProgress?.({ done, total })

  async function lane() {
    while (next < total && !failed) {
      const file = files[next++]
      try {
        last = await send(file)
      } catch (error) {
        failed = true
        throw error
      }
      done += 1
      onProgress?.({ done, total })
    }
  }

  await Promise.all(Array.from({ length: Math.min(atOnce, total) }, lane))
  return last
}
