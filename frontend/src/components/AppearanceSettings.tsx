import { useId } from 'react'
import type { ReactNode } from 'react'
import { RadioGroup, RadioGroupItem } from '@/components/kit/radio-group'
import type { Contrast, TextSize, Theme } from '../appearance'
import { cx } from './classes'

interface Option<T extends string> {
  value: T
  label: string
  hint: string
  preview: ReactNode
}

const THEMES: Option<Theme>[] = [
  {
    value: 'system',
    label: 'Match my computer',
    hint: 'Light or dark, as your computer is set.',
    preview: <ThemePreview split />,
  },
  { value: 'light', label: 'Light', hint: 'White pages and maroon accents.', preview: <ThemePreview /> },
  { value: 'dark', label: 'Dark', hint: 'Dark gray pages, easier on the eyes at night.', preview: <ThemePreview dark /> },
]

const TEXT_SIZES: Option<TextSize>[] = [
  { value: 'default', label: 'Default', hint: 'The standard size.', preview: <Sample size="text-base" /> },
  { value: 'large', label: 'Large', hint: 'About an eighth larger.', preview: <Sample size="text-lg" /> },
  { value: 'larger', label: 'Larger', hint: 'A quarter larger.', preview: <Sample size="text-xl" /> },
]

const CONTRASTS: Option<Contrast>[] = [
  {
    value: 'system',
    label: 'Match my computer',
    hint: 'More contrast when your computer asks for it.',
    preview: <ContrastPreview split />,
  },
  { value: 'standard', label: 'Standard', hint: 'Texas A&M grays.', preview: <ContrastPreview /> },
  {
    value: 'more',
    label: 'More contrast',
    hint: 'Darker text and stronger borders.',
    preview: <ContrastPreview more />,
  },
]

// How the app looks: chosen here only, so it never changes by surprise elsewhere. Each choice
// takes effect at once and is saved with the account.
export default function AppearanceSettings({
  theme,
  textSize,
  contrast,
  onChange,
}: {
  theme: Theme
  textSize: TextSize
  contrast: Contrast
  onChange: (patch: { theme?: Theme; text_size?: TextSize; contrast?: Contrast }) => void
}) {
  return (
    <div className="space-y-6">
      <Choice label="Theme" options={THEMES} value={theme} onChange={(value) => onChange({ theme: value })} />
      <Choice
        label="Text size"
        options={TEXT_SIZES}
        value={textSize}
        onChange={(value) => onChange({ text_size: value })}
      />
      <Choice label="Contrast" options={CONTRASTS} value={contrast} onChange={(value) => onChange({ contrast: value })} />
      <p className="text-sm text-slate-600">Saved to your account, so it looks the same on any computer you sign in on.</p>
    </div>
  )
}

// One choice as a row of cards with a small picture of each; a radio group, so arrow keys move
// between the cards
function Choice<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: Option<T>[]
  value: T
  onChange: (value: T) => void
}) {
  const id = useId()
  return (
    <fieldset>
      <legend id={`${id}-label`} className="text-sm font-semibold text-slate-900">
        {label}
      </legend>
      <RadioGroup
        aria-labelledby={`${id}-label`}
        value={value}
        onValueChange={(next) => onChange(next as T)}
        className="mt-2 grid gap-2 sm:grid-cols-3"
      >
        {options.map((option) => (
          <label
            key={option.value}
            htmlFor={`${id}-${option.value}`}
            className={cx(
              'flex cursor-pointer flex-col gap-2 rounded-lg border p-2.5 transition-colors',
              value === option.value
                ? 'border-link bg-brand-50 ring-1 ring-link'
                : 'border-slate-300 hover:bg-slate-50',
            )}
          >
            <span aria-hidden className="block">
              {option.preview}
            </span>
            <span className="flex items-start gap-2">
              <RadioGroupItem id={`${id}-${option.value}`} value={option.value} className="mt-0.5 border-slate-300 shadow-none" />
              <span className="min-w-0">
                <span className="block text-sm font-semibold text-slate-900">{option.label}</span>
                <span className="block text-xs text-slate-600">{option.hint}</span>
              </span>
            </span>
          </label>
        ))}
      </RadioGroup>
    </fieldset>
  )
}

// A tiny window in fixed colors, so each card shows its own theme whatever the current one is
function ThemePreview({ dark = false, split = false }: { dark?: boolean; split?: boolean }) {
  if (split) {
    return (
      <span className="flex h-16 overflow-hidden rounded-md ring-1 ring-slate-300">
        <span className="w-1/2 overflow-hidden">
          <Window dark={false} />
        </span>
        <span className="w-1/2 overflow-hidden">
          <Window dark />
        </span>
      </span>
    )
  }
  return (
    <span className="block h-16 overflow-hidden rounded-md ring-1 ring-slate-300">
      <Window dark={dark} />
    </span>
  )
}

function Window({ dark }: { dark: boolean }) {
  const surface = dark ? 'bg-[#202020]' : 'bg-[#ffffff]'
  const line = dark ? 'bg-[#4a4a4a]' : 'bg-[#d1d1d1]'
  const text = dark ? 'bg-[#d1d1d1]' : 'bg-[#535353]'
  const link = dark ? 'bg-[#d19a9a]' : 'bg-[#500000]'
  return (
    <span className={cx('flex h-16 w-full min-w-24 flex-col', surface)}>
      <span className="h-2.5 shrink-0 bg-[#500000]" />
      <span className="flex flex-1 flex-col gap-1.5 p-2">
        <span className={cx('h-1.5 w-3/5 rounded-full', text)} />
        <span className={cx('h-1 w-4/5 rounded-full', line)} />
        <span className={cx('h-1.5 w-2/5 rounded-full', link)} />
      </span>
    </span>
  )
}

function Sample({ size }: { size: string }) {
  return (
    <span className="flex h-16 items-center justify-center rounded-md bg-slate-50 ring-1 ring-slate-200">
      <span className={cx('font-semibold text-slate-900', size)}>Aa</span>
    </span>
  )
}

function ContrastPreview({ more = false, split = false }: { more?: boolean; split?: boolean }) {
  const swatch = (strong: boolean) => (
    <span className="flex flex-1 flex-col justify-center gap-1.5 bg-[#ffffff] px-2">
      <span className={cx('h-1.5 w-4/5 rounded-full', strong ? 'bg-[#000000]' : 'bg-[#535353]')} />
      <span className={cx('h-1.5 w-3/5 rounded-full', strong ? 'bg-[#202020]' : 'bg-[#858585]')} />
      <span className={cx('h-4 w-3/5 rounded-sm border', strong ? 'border-[#535353]' : 'border-[#d1d1d1]')} />
    </span>
  )
  return (
    <span className="flex h-16 overflow-hidden rounded-md ring-1 ring-slate-300">
      {split ? (
        <>
          {swatch(false)}
          {swatch(true)}
        </>
      ) : (
        swatch(more)
      )}
    </span>
  )
}
