import { severityRank } from './status'
import type { ReviewIssue } from './types'

export interface IssueWording {
  // Short name of the kind of issue
  title: string
  // One sentence a non-expert can act on
  explanation: string
}

const WORDING: Record<string, IssueWording> = {
  alt_missing: {
    title: 'Figure has no description',
    explanation: 'A screen reader has nothing to say for this figure yet.',
  },
  tagged_pdf_unavailable: {
    title: 'No PDF version was made',
    explanation: 'The accessible file is ready, but the PDF could not be exported from it.',
  },
  tagged_pdf_not_compliant: {
    title: 'PDF version needs a check',
    explanation: 'An automatic checker found parts of the PDF that do not fully meet the PDF/UA standard.',
  },
  alt_low_coverage: {
    title: 'Description leaves out visible labels',
    explanation: 'The description does not mention enough of the text shown in the figure.',
  },
  alt_length_outlier: {
    title: 'Description is very long',
    explanation: 'Short alt text is easier to listen to. Longer detail belongs in the extended description.',
  },
  alt_forbidden_opener: {
    title: 'Description starts with “Image of”',
    explanation: 'Screen readers already announce that it is an image, so this wording is redundant.',
  },
  alt_near_duplicate: {
    title: 'Description repeats nearby text',
    explanation: 'It says almost the same thing as the text next to the figure.',
  },
  alt_file_name: {
    title: 'Description looks like a file name',
    explanation: 'It should say what the figure shows, not what the file is called.',
  },
  contradicts_source: {
    title: 'Description does not match the figure',
    explanation: 'It mentions something that is not actually in the figure, or gets a count wrong.',
  },
  formula_changed: {
    title: 'An equation was altered',
    explanation: 'The equation no longer matches what you wrote, so the change was blocked.',
  },
  formula_alt_missing: {
    title: 'Equation has no readable text',
    explanation: 'A screen reader cannot read this equation aloud yet.',
  },
  formula_read_as_stored: {
    title: 'Equation read from its stored text',
    explanation:
      'It could not be read from the page, so a screen reader reads the text the PDF stores, which can be out of order. Check it.',
  },
  visual_change: {
    title: 'The page looked different after tagging',
    explanation: 'Adding accessibility tags moved something on this page, so the change was blocked.',
  },
  unmarked_content: {
    title: 'Some text is not in the reading order',
    explanation: 'A screen reader may skip or misplace text that is not tagged. Decorative text is fine.',
  },
  broken_mcid_link: {
    title: 'Part of a page is not linked into the document structure',
    explanation: 'A screen reader may skip that part of the page.',
  },
  structure_content_missing: {
    title: 'Visible content is missing from the reading order',
    explanation: 'This content is on the page but is not part of the tagged structure.',
  },
  tag_marker_missing: {
    title: 'A tag could not be placed',
    explanation: 'The element exists but its tag could not be attached to the page.',
  },
  overlay_repeat_tagged: {
    title: 'Step-by-step slide repeats content',
    explanation: 'Slides that reveal content in steps repeat earlier content, and a screen reader may read it twice.',
  },
  overlay_marker_missing: {
    title: 'A step-by-step slide could not be tagged',
    explanation: 'One of the reveal steps has no tag, so it may be skipped.',
  },
  overlay_page_invalid: {
    title: 'A step-by-step slide points at the wrong page',
    explanation: 'The tag refers to a page that does not exist.',
  },
  not_handled: {
    title: 'Unsupported LaTeX',
    explanation: 'This part of your slides is passed through unchanged, because the tool does not understand it yet.',
  },
  missing_image: {
    title: 'Image file not found',
    explanation: 'The file refers to a picture that was not uploaded, so it could not be described. Upload it with the file, or describe it yourself.',
  },
  coverage_unavailable: {
    title: 'Label check not possible',
    explanation: 'This figure was not drawn from source code, so its labels cannot be listed exactly and checked against the description.',
  },
  heading_level_skipped: {
    title: 'Heading skips a level',
    explanation: 'A heading jumps more than one level deeper than the one before it, which breaks the outline readers navigate by.',
  },
  vague_link_text: {
    title: 'Link text says nothing on its own',
    explanation: 'Words like "here" or "click here" do not say where a link goes when read out of context.',
  },
  capability_input_missing: {
    title: 'Figure could not be sent for description',
    explanation: 'The figure image was not available, so no description was requested.',
  },
  unmarked_fragile: {
    title: 'Slide left untagged (verbatim code)',
    explanation: 'Slides with verbatim code cannot be tagged safely and were left as they are.',
  },
  unmarked_recovered: {
    title: 'Slide left untagged',
    explanation: 'Tagging this slide broke compilation, so it was skipped. Your own source is fine.',
  },
  tex_errors_tolerated: {
    title: 'LaTeX reported small errors',
    explanation: 'The PDF was still produced, the same as on Overleaf.',
  },
  duplicate_title: {
    title: 'Slides share a title',
    explanation: 'Screen reader users jump between slides by title, so repeated titles look like one slide.',
  },
  low_contrast: {
    title: 'Text is hard to read against its background',
    explanation: 'The text color is too close to the background. Use a darker or lighter color.',
  },
  contrast_fixed: {
    title: 'Faint text was made readable',
    explanation:
      'Text too close to its background color now uses a darker or lighter shade of the same color, so it can be read.',
  },
  slide_missing_title: {
    title: 'Slide has no title',
    explanation: 'Screen reader users cannot find this slide in the slide list.',
  },
  title_not_first: {
    title: 'Title is not read first',
    explanation: 'Moving it automatically would change the slide, so reorder it in PowerPoint.',
  },
  layout_review_disagreement: {
    title: 'Check this part of the page',
    explanation:
      'The layout rules and the vision review read this part differently, and it could not be settled automatically.',
  },
  pdf_scanned_pages: {
    title: 'Some pages are scans',
    explanation: 'These pages are pictures of text, so they are described as pictures. Run text recognition (OCR) for better results.',
  },
  pdf_ocr_pages: {
    title: 'Scanned pages were read by text recognition',
    explanation:
      'These pages are pictures of text. Their words were recognised (OCR) and added invisibly, so a screen reader can read them. Recognition can make mistakes, so check them.',
  },
  pdf_scanned: {
    title: 'This PDF is a scan',
    explanation: 'Its pages are pictures with no text a screen reader can read. Run text recognition (OCR) on it, then upload it again.',
  },
  pdf_rotated_pages: {
    title: 'Some pages are turned sideways',
    explanation: 'Their reading order is checked less reliably. Check those pages.',
  },
  pdf_password: {
    title: 'This PDF needs a password',
    explanation: 'Save a copy without the password and upload it.',
  },
  pdf_unreadable: {
    title: 'This file could not be read as a PDF',
    explanation: 'It may be damaged. Export it to PDF again and upload the new copy.',
  },
  pdf_retagged: {
    title: 'Tags were rebuilt',
    explanation:
      'This PDF was already tagged. Its tags now follow the page, keeping the descriptions its pictures had and what it marked as decoration.',
  },
  remote_image_not_described: {
    title: 'Picture from the web has no description',
    explanation:
      'It is not downloaded, so it could not be described. Write a description in its alt text, or upload the picture with your notes.',
  },
  link_without_text: {
    title: 'Link has no words',
    explanation: 'A screen reader can only read out its web address. Give the link words that say where it goes.',
  },
  table_header_empty: {
    title: 'Table columns have no names',
    explanation: 'The header row is empty, so a screen reader cannot say which column a cell is in.',
  },
  outline_failed: {
    title: 'Headings were not decided',
    explanation: 'Which lines are headings could not be decided this time, so they were left as text. Run it again, or mark headings yourself.',
  },
  structure_not_read: {
    title: 'Layout could not be read',
    explanation:
      'The headings, lists and tables of this text file could not be told apart safely, so its text is kept as it is. Mark headings by underlining them with = or - signs.',
  },
  structure_not_written: {
    title: 'Structure could not be written',
    explanation: 'The headings, lists and tables could not be written without changing the text, so the text is kept as it is.',
  },
  encoding_repaired: {
    title: 'Garbled characters were repaired',
    explanation: 'Some characters had been saved in two encodings at once, such as â€™ for ’. They were put back.',
  },
  embedded_file_not_shown: {
    title: 'Embedded note or file is not shown',
    explanation:
      'The web page can only name what this line shows from another note or file. Copy what matters into these notes.',
  },
  frame_without_title: {
    title: 'Embedded frame has no title',
    explanation: 'A screen reader cannot say what the embedded content is. Give the frame a title.',
  },
  no_headings: {
    title: 'No headings',
    explanation: 'Without headings, screen reader users cannot jump between the parts of the document.',
  },
  content_changed: {
    title: 'Fixes were not written',
    explanation: 'Writing the fixes would have changed the document’s text, so the original was kept unchanged.',
  },
  reading_order_unclear: {
    title: 'Check the reading order',
    explanation:
      'This slide can be read in more than one order, so it was left as it is. Check it in PowerPoint under Arrange > Reading Order.',
  },
  layout_change_undone: {
    title: 'A fix was undone to keep the look unchanged',
    explanation: 'The change altered how a slide or page looks, so it was reversed. You can make it by hand.',
  },
  figure_image_unavailable: {
    title: 'Figure could not be shown to the describer',
    explanation: 'No picture of this figure could be made, so it was not described.',
  },
  table_header_unchecked: {
    title: 'Table header row not marked',
    explanation: 'The first row looks like a header. Turn on Header Row in PowerPoint if the look is fine.',
  },
  table_without_headers: {
    title: 'Table has no header cells',
    explanation: 'Its columns have no names a screen reader can announce. Make the first row header cells (<th>).',
  },
  frame_titled: {
    title: 'Embedded frame was given a title',
    explanation: 'The title says where the frame comes from and which part of the page it is in. Change it if it should say more.',
  },
  empty_heading: {
    title: 'Heading has no words',
    explanation: 'A screen reader announces an empty heading. Put words in it or remove it.',
  },
  list_item_outside_list: {
    title: 'List item outside a list',
    explanation: 'A screen reader does not say it is part of a list. Put it inside a <ul> or <ol>.',
  },
  list_contains_other: {
    title: 'List holds more than items',
    explanation: 'A list should hold only items (<li>), or a screen reader may count its items wrongly.',
  },
  typed_list: {
    title: 'List typed as text',
    explanation:
      'These lines start with bullets or numbers typed as characters, so a screen reader does not say they are a list or how long it is.',
  },
  form_field_without_label: {
    title: 'Form field has no label',
    explanation: 'A screen reader cannot say what to enter. Give the field a <label>.',
  },
  button_without_text: {
    title: 'Button has no words',
    explanation: 'A screen reader cannot say what the button does. Put words in it.',
  },
  media_without_captions: {
    title: 'Video has no captions',
    explanation: 'People who cannot hear it cannot follow. Add a captions file.',
  },
  audio_needs_transcript: {
    title: 'Recording needs a transcript',
    explanation: 'Put a transcript on the page for people who cannot hear it.',
  },
  media_autoplay: {
    title: 'Plays on its own',
    explanation: 'Sound that starts by itself talks over a screen reader. Remove autoplay.',
  },
  embedded_content_unnamed: {
    title: 'Embedded content has no name',
    explanation: 'A screen reader cannot say what it is. Give it a title or a text alternative.',
  },
  svg_without_name: {
    title: 'Drawing has no description',
    explanation:
      'This drawing (<svg>) has no name, so a screen reader skips it or reads its parts. Describe it, or mark it as decoration.',
  },
  moving_text: {
    title: 'Text moves or blinks',
    explanation: 'It distracts and cannot be paused. Show it as ordinary text.',
  },
  moving_text_stopped: {
    title: 'Moving text now stands still',
    explanation: 'Text that scrolls or blinks cannot be paused and distracts, so it is shown as ordinary text.',
  },
  page_refreshes: {
    title: 'Page reloads on its own',
    explanation: 'It can take away what someone was reading. Remove the automatic refresh.',
  },
  scripts_not_run: {
    title: 'Scripts were not run',
    explanation: 'The page was checked as it shows before its scripts run. Anything they add was not checked.',
  },
  maths_needs_script: {
    title: 'Maths is drawn by a script',
    explanation: 'MathJax or KaTeX draws this maths when the page opens and reads it aloud, so it was left as written.',
  },
  page_built_by_scripts: {
    title: 'Page is built by scripts',
    explanation:
      'The file holds almost none of what the page shows. Save the page from the browser as it appears, and upload that.',
  },
  description_rejected: {
    title: 'A description was rejected',
    explanation: 'It quoted text that is not in the figure, so it was not used.',
  },
}

export function describeIssue(issue: ReviewIssue): IssueWording {
  return (
    WORDING[issue.code] ?? {
      title: issue.message.length > 70 ? `${issue.message.slice(0, 69)}…` : issue.message,
      explanation: issue.message,
    }
  )
}

export function severityWord(severity: string): string {
  switch (severity) {
    case 'error':
      return 'Problem'
    case 'veto':
      return 'Blocked'
    case 'warning':
      return 'Check'
    case 'info':
      return 'Note'
    default:
      return severity
  }
}

// Where an issue happened, in words a person can use: a page, or a count of items
export function issueWhere(issue: ReviewIssue): string | null {
  const page = issue.details?.page
  if (typeof page === 'number') return `Page ${page}`
  // Text files such as Markdown and plain text have lines, not pages
  const line = issue.details?.line
  if (typeof line === 'number') return `Line ${line}`
  const quoted = issue.details?.quoted_label
  if (typeof quoted === 'string') return `mentions “${quoted}”`
  return null
}

export interface IssueGroup {
  code: string
  title: string
  explanation: string
  severity: string
  issues: ReviewIssue[]
}

// One group per kind of issue, worst first, so 65 identical errors read as one line
export function groupIssues(issues: ReviewIssue[]): IssueGroup[] {
  const groups = new Map<string, IssueGroup>()
  for (const issue of issues) {
    const wording = describeIssue(issue)
    const existing = groups.get(issue.code)
    if (existing) {
      existing.issues.push(issue)
      if (severityRank(issue.severity) < severityRank(existing.severity)) existing.severity = issue.severity
    } else {
      groups.set(issue.code, {
        code: issue.code,
        title: wording.title,
        explanation: wording.explanation,
        severity: issue.severity,
        issues: [issue],
      })
    }
  }
  return [...groups.values()].sort(
    (a, b) =>
      severityRank(a.severity) - severityRank(b.severity) || b.issues.length - a.issues.length,
  )
}
