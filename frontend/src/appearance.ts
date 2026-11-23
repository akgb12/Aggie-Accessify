// How the app looks for one person: light or dark, the text size and the contrast. Each follows
// the computer's own setting unless the person picks one in Settings. The choice is saved with
// the account, and a copy is kept in this browser so the first paint already looks right.

export type Theme = 'system' | 'light' | 'dark'
export type TextSize = 'default' | 'large' | 'larger'
export type Contrast = 'system' | 'standard' | 'more'

export interface Appearance {
  theme: Theme
  text_size: TextSize
  contrast: Contrast
}

export interface SystemLook {
  dark: boolean
  moreContrast: boolean
}

export const DEFAULT_APPEARANCE: Appearance = { theme: 'system', text_size: 'default', contrast: 'system' }

export const STORAGE_KEY = 'aggie-accessify-appearance'

const THEMES: Theme[] = ['system', 'light', 'dark']
const TEXT_SIZES: TextSize[] = ['default', 'large', 'larger']
const CONTRASTS: Contrast[] = ['system', 'standard', 'more']

export function resolveAppearance(appearance: Appearance, system: SystemLook) {
  return {
    dark: appearance.theme === 'dark' || (appearance.theme === 'system' && system.dark),
    moreContrast:
      appearance.contrast === 'more' || (appearance.contrast === 'system' && system.moreContrast),
    textSize: appearance.text_size,
  }
}

// Only known values are kept, so an old or edited copy can never break the page
export function cleanAppearance(value: unknown): Appearance {
  const given = (typeof value === 'object' && value !== null ? value : {}) as Partial<Appearance>
  return {
    theme: THEMES.includes(given.theme as Theme) ? (given.theme as Theme) : DEFAULT_APPEARANCE.theme,
    text_size: TEXT_SIZES.includes(given.text_size as TextSize)
      ? (given.text_size as TextSize)
      : DEFAULT_APPEARANCE.text_size,
    contrast: CONTRASTS.includes(given.contrast as Contrast)
      ? (given.contrast as Contrast)
      : DEFAULT_APPEARANCE.contrast,
  }
}

export function systemLook(): SystemLook {
  const matches = (query: string) =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches
  return {
    dark: matches('(prefers-color-scheme: dark)'),
    moreContrast: matches('(prefers-contrast: more)'),
  }
}

export function applyAppearance(appearance: Appearance, root: HTMLElement = document.documentElement) {
  const look = resolveAppearance(appearance, systemLook())
  root.classList.toggle('dark', look.dark)
  root.classList.toggle('contrast-more', look.moreContrast)
  if (look.textSize === 'default') delete root.dataset.textSize
  else root.dataset.textSize = look.textSize
}

export function storedAppearance(): Appearance {
  try {
    return cleanAppearance(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null'))
  } catch {
    return DEFAULT_APPEARANCE
  }
}

export function storeAppearance(appearance: Appearance) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(cleanAppearance(appearance)))
  } catch {
    // Storage can be blocked; the account still holds the choice
  }
}

// Calls back when the computer's dark mode or contrast setting changes, for choices that follow it
export function watchSystemLook(onChange: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const queries = ['(prefers-color-scheme: dark)', '(prefers-contrast: more)'].map((query) =>
    window.matchMedia(query),
  )
  queries.forEach((query) => query.addEventListener('change', onChange))
  return () => queries.forEach((query) => query.removeEventListener('change', onChange))
}
