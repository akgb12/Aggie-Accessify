const UNITS = ['B', 'KB', 'MB', 'GB']

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '–'
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  const digits = unit === 0 || value >= 100 ? 0 : 1
  return `${value.toFixed(digits)} ${UNITS[unit]}`
}

const RELATIVE_STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 365 * 24 * 3600],
  ['month', 30 * 24 * 3600],
  ['day', 24 * 3600],
  ['hour', 3600],
  ['minute', 60],
]

export function relativeTime(iso: string, now: number = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000)
  if (Number.isNaN(seconds)) return '–'
  if (Math.abs(seconds) < 45) return 'just now'
  const formatter = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
  for (const [unit, size] of RELATIVE_STEPS) {
    if (Math.abs(seconds) >= size) return formatter.format(Math.round(seconds / size), unit)
  }
  return formatter.format(Math.round(seconds / 60), 'minute')
}

export function formatDuration(milliseconds: number): string {
  const total = Math.max(0, Math.floor(milliseconds / 1000))
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return minutes > 0 ? `${minutes}m ${seconds.toString().padStart(2, '0')}s` : `${seconds}s`
}

export function formatCost(value: string | number): string {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return '–'
  return amount === 0 ? '$0.00' : `$${amount.toFixed(amount < 0.01 ? 4 : 2)}`
}

export type ScoreTone = 'success' | 'warning' | 'danger'

export function scoreTone(score: number | null): ScoreTone {
  if (score === null) return 'warning'
  if (score >= 90) return 'success'
  if (score >= 60) return 'warning'
  return 'danger'
}

export function fileKind(
  path: string,
): 'tex' | 'deck' | 'document' | 'pdf' | 'page' | 'notes' | 'image' | 'style' | 'other' {
  const extension = path.split('.').pop()?.toLowerCase() ?? ''
  if (extension === 'tex') return 'tex'
  if (extension === 'pptx') return 'deck'
  if (extension === 'docx') return 'document'
  if (extension === 'pdf') return 'pdf'
  if (['html', 'htm'].includes(extension)) return 'page'
  if (['md', 'markdown', 'qmd', 'rmd', 'txt', 'text'].includes(extension)) return 'notes'
  if (['png', 'jpg', 'jpeg', 'gif', 'svg', 'eps', 'webp'].includes(extension)) return 'image'
  if (['sty', 'cls', 'bst', 'bib'].includes(extension)) return 'style'
  return 'other'
}

// What a person's file is called while it is being made accessible
export function materialName(path: string): string {
  const lower = path.toLowerCase()
  if (lower.endsWith('.docx')) return 'your document'
  if (lower.endsWith('.pdf')) return 'your PDF'
  if (/\.html?$/.test(lower)) return 'your web page'
  if (/\.(md|markdown|qmd|rmd|txt|text)$/.test(lower)) return 'your notes'
  return 'your slides'
}

// A web page that can be opened and edited in the app
export function isWebPage(path: string): boolean {
  return /\.html?$/i.test(path)
}

export type Material = 'slides' | 'document'

// Slides are PowerPoint and Beamer decks, and PDFs whose pages are slides; everything else (Word,
// PDFs of pages, web pages, notes) is a document, read from top to bottom
export function materialOf(review: { source_format: string; containers: { kind: string }[] }): Material {
  if (['tex-beamer', 'pptx'].includes(review.source_format)) return 'slides'
  if (review.source_format === 'pdf') return review.containers[0]?.kind === 'slide' ? 'slides' : 'document'
  return 'document'
}

export function readsAsPages(review: { source_format: string; containers: { kind: string }[] }): boolean {
  return materialOf(review) === 'document'
}

// What one part of a file is called: a slide, a page, or a section of a document
export function partWord(kind: string | null | undefined): string {
  if (kind === 'slide') return 'Slide'
  if (kind === 'page') return 'Page'
  return 'Section'
}

// Each element learns what kind of part it is in, and that part's name, so its labels can
// say slide, page or the heading it comes under
export function withPartKinds<
  T extends {
    source_format: string
    pages?: unknown[]
    containers: { id: string; kind: string; title_element_id: string | null; element_ids?: string[] }[]
    elements: ReviewElementLike[]
  },
>(review: T): T {
  const kinds = new Map(review.containers.map((container) => [container.id, container.kind]))
  const elementsById = new Map(review.elements.map((element) => [element.id, element]))
  const names = new Map<string, string>()
  if (materialOf(review) === 'document' && (review.pages?.length ?? 0) === 0) {
    // A document read whole: each element comes under the heading before it
    let current = 'Start of the document'
    for (const element of orderedElements(review)) {
      if (isHeading(element) && element.text) current = element.text
      names.set(element.id, current)
    }
  } else {
    review.containers.forEach((container, position) => {
      const name = partName(container, containerTitle(container, elementsById), position)
      for (const id of container.element_ids ?? []) names.set(id, name)
    })
  }
  return {
    ...review,
    elements: review.elements.map((element) => ({
      ...element,
      part_kind: kinds.get(element.id.split('/')[0]) ?? null,
      part_name: names.get(element.id) ?? null,
    })),
  }
}

interface ReviewElementLike {
  id: string
  type: string
  text: string | null
  role?: string | null
  subtype?: string | null
  part_kind?: string | null
  part_name?: string | null
}

// An element a screen reader announces as a heading: a heading, or a line made into one
export function isHeading(element: { type: string; role?: string | null }): boolean {
  return element.type === 'heading' || element.type === 'document_title' || /^H[1-6]$/.test(element.role ?? '')
}

export function headingLevel(element: { type: string; role?: string | null }): number {
  const level = /^H([1-6])$/.exec(element.role ?? '')
  return level ? Number(level[1]) : element.type === 'document_title' ? 1 : 2
}

// Every element in reading order, part by part
export function orderedElements<E extends { id: string }>(review: {
  containers: { element_ids?: string[] }[]
  elements: E[]
}): E[] {
  const byId = new Map(review.elements.map((element) => [element.id, element]))
  const seen = new Set<string>()
  const ordered: E[] = []
  for (const container of review.containers) {
    for (const id of container.element_ids ?? []) {
      const element = byId.get(id)
      if (element && !seen.has(id)) {
        seen.add(id)
        ordered.push(element)
      }
    }
  }
  for (const element of review.elements) if (!seen.has(element.id)) ordered.push(element)
  return ordered
}

export interface DocumentSection<E> {
  key: string
  name: string
  heading: E | null
  elements: E[]
}

// A document read whole, split where a reader hears a heading of level 1 to 3; deeper headings
// stay inside their section. The outline step's decision is about the whole document, so it is
// left out.
export function documentSections<E extends ReviewElementLike>(review: {
  containers: { element_ids?: string[] }[]
  elements: E[]
}): DocumentSection<E>[] {
  const sections: DocumentSection<E>[] = []
  for (const element of orderedElements(review)) {
    if (element.subtype === 'document_outline') continue
    const opens = isHeading(element) && headingLevel(element) <= 3 && Boolean(element.text)
    if (opens || sections.length === 0) {
      sections.push({
        key: element.id,
        name: opens ? (element.text ?? '') : 'Start of the document',
        heading: opens ? element : null,
        elements: [],
      })
    }
    sections[sections.length - 1].elements.push(element)
  }
  return sections
}

// The name a reader knows a part by: a section by its heading, a slide or page by its number
export function partName(
  container: { id: string; kind: string },
  title: string,
  position: number,
): string {
  if (container.kind === 'section') {
    if (title) return title
    return position === 0 ? 'Start of the document' : `Section ${position + 1}`
  }
  const label = containerLabel(container.id, container.kind)
  return title ? `${label} · ${title}` : label
}

export function shortElementId(id: string): string {
  const parts = id.split('/')
  return parts[parts.length - 1] || id
}

const TYPE_LABELS: Record<string, string> = {
  title_page: 'Title page',
  document_title: 'Title',
  heading: 'Heading',
  paragraph: 'Text',
  list: 'List',
  list_item: 'Bullet',
  figure: 'Figure',
  formula: 'Formula',
  table: 'Table',
  block: 'Block',
  unknown: 'Unsupported content',
}

export function typeLabel(type: string): string {
  const known = TYPE_LABELS[type]
  if (known) return known
  const spaced = type.replace(/_/g, ' ').trim()
  return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1) : 'Element'
}

function stripIndex(segment: string): string {
  return segment.replace(/_\d+$/, '')
}

// The title of a slide or section. A Word section starts at a line that looked like a
// heading, and that line names the section only if it is a heading now.
export function containerTitle(
  container: { id: string; kind?: string; title_element_id: string | null },
  elementsById: Map<string, { type: string; text: string | null; role?: string | null }>,
): string {
  const element = container.title_element_id ? elementsById.get(container.title_element_id) : undefined
  if (!element?.text) return ''
  const section = container.kind ? container.kind === 'section' : container.id.startsWith('section_')
  const named = !section || ['heading', 'document_title'].includes(element.type) || /^H\d$/.test(element.role ?? '')
  return named ? element.text : ''
}

// "slide_04" becomes "Slide 4", or "Page 4" or "Section 4" when the part is one of those
export function containerLabel(id: string, kind?: string | null): string {
  const match = /^(.*?)_0*(\d+)$/.exec(id)
  if (!match) return typeLabel(id)
  const name = kind ? partWord(kind) : typeLabel(match[1])
  return `${name} ${match[2]}`
}

export interface ElementLabel {
  title: string
  subtitle: string
}

const SUBTYPE_LABELS: Record<string, string> = {
  document_outline: 'Document outline',
  equation: 'Equation',
  chart: 'Chart',
}

// What kind of element this is: a slide's heading is its title; in a document a heading,
// or a line made into one, says its level
export function kindLabel(element: {
  id: string
  type: string
  subtype?: string | null
  role?: string | null
  part_kind?: string | null
}): string {
  const special = element.subtype ? SUBTYPE_LABELS[element.subtype] : undefined
  if (special) return special
  const kind = element.part_kind ?? (element.id.startsWith('section_') ? 'section' : 'slide')
  if (kind === 'slide') return element.type === 'heading' ? 'Slide title' : typeLabel(element.type)
  const level = /^H([1-6])$/.exec(element.role ?? '')
  if (level && ['heading', 'paragraph', 'document_title'].includes(element.type)) return `Heading ${level[1]}`
  return typeLabel(element.type)
}

// Human wording for an element, so raw ids like slide_01/title_page_01/paragraph_03 stay hidden
export function elementLabel(element: {
  id: string
  type: string
  text: string | null
  subtype?: string | null
  role?: string | null
  alt?: string | null
  part_kind?: string | null
  part_name?: string | null
}): ElementLabel {
  const segments = element.id.split('/')
  const kind = kindLabel(element)
  const where = [element.part_name || containerLabel(segments[0], element.part_kind)]
  for (const segment of segments.slice(1, -1)) where.push(typeLabel(stripIndex(segment)))
  // A figure or equation has no text of its own, so its description names it
  const excerpt = (element.text || element.alt)?.replace(/\s+/g, ' ').trim()
  if (excerpt) {
    const short = excerpt.length > 70 ? `${excerpt.slice(0, 69)}…` : excerpt
    return { title: short, subtitle: [...where, kind].join(' · ') }
  }
  return { title: kind, subtitle: where.join(' · ') }
}
