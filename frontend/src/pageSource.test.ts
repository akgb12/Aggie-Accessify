import { describe, expect, it } from 'vitest'
import { fileKind, isWebPage, materialName } from './format'
import { isSaveShortcut, saveStatusLabel } from './pageSource'
import { versionSource } from './versions'
import type { FileVersion } from './types'

const key = { key: 's', metaKey: false, ctrlKey: false, altKey: false, shiftKey: false }

describe('editing a web page', () => {
  it('knows a web page by its name', () => {
    expect(isWebPage('week1.html')).toBe(true)
    expect(isWebPage('Notes/Old.HTM')).toBe(true)
    expect(isWebPage('notes.md')).toBe(false)
    expect(fileKind('week1.html')).toBe('page')
    expect(materialName('week1.htm')).toBe('your web page')
  })

  it('saves on Ctrl+S or Command+S only', () => {
    expect(isSaveShortcut({ ...key, ctrlKey: true })).toBe(true)
    expect(isSaveShortcut({ ...key, metaKey: true, key: 'S' })).toBe(true)
    expect(isSaveShortcut(key)).toBe(false)
    expect(isSaveShortcut({ ...key, ctrlKey: true, shiftKey: true })).toBe(false)
  })

  it('says where saving is up to', () => {
    expect(saveStatusLabel('saved', 3)).toBe('Saved as version 3')
    expect(saveStatusLabel('unsaved', 3)).toBe('Unsaved changes')
    expect(saveStatusLabel('replaced', 3)).toBe('A newer version was saved')
  })

  it('names a version saved from the editor', () => {
    expect(versionSource({ source: 'edit' } as FileVersion)).toBe('Edited here')
  })
})
