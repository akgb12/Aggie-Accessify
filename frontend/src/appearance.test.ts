import { describe, expect, it } from 'vitest'
import { DEFAULT_APPEARANCE, cleanAppearance, resolveAppearance } from './appearance'

const lightComputer = { dark: false, moreContrast: false }
const darkComputer = { dark: true, moreContrast: true }

describe('appearance', () => {
  it('follows the computer until the person picks', () => {
    expect(resolveAppearance(DEFAULT_APPEARANCE, lightComputer)).toEqual({
      dark: false,
      moreContrast: false,
      textSize: 'default',
    })
    expect(resolveAppearance(DEFAULT_APPEARANCE, darkComputer)).toEqual({
      dark: true,
      moreContrast: true,
      textSize: 'default',
    })
  })

  it('keeps what the person picked whatever the computer says', () => {
    const picked = { theme: 'light', text_size: 'larger', contrast: 'standard' } as const
    expect(resolveAppearance(picked, darkComputer)).toEqual({
      dark: false,
      moreContrast: false,
      textSize: 'larger',
    })
    expect(resolveAppearance({ ...picked, theme: 'dark', contrast: 'more' }, lightComputer)).toMatchObject({
      dark: true,
      moreContrast: true,
    })
  })

  it('never lets an unknown saved value through', () => {
    expect(cleanAppearance({ theme: 'sepia', text_size: 'huge', contrast: 'more' })).toEqual({
      theme: 'system',
      text_size: 'default',
      contrast: 'more',
    })
    expect(cleanAppearance(null)).toEqual(DEFAULT_APPEARANCE)
  })
})
