import { statusStyle } from '../status'

// The status colors as theme colors: the page images keep their fixed colors, but a sample on
// the app's own surfaces follows the theme, so it shows on dark gray too
const THEMED: Record<string, string> = {
  '#166534': 'var(--color-success)',
  '#1e40af': 'var(--color-info)',
  '#92400e': 'var(--color-warning)',
  '#b91c1c': 'var(--color-danger)',
  '#626262': 'var(--color-slate-500)',
}

// A small line sample showing a status color and dash pattern
export default function StatusSwatch({ status, size = 22 }: { status: string; size?: number }) {
  const style = statusStyle(status)
  return (
    <svg aria-hidden width={size} height="10" viewBox={`0 0 ${size} 10`} className="shrink-0">
      <line
        x1="1"
        y1="5"
        x2={size - 1}
        y2="5"
        stroke={THEMED[style.color] ?? style.color}
        strokeWidth="3"
        strokeLinecap="round"
        strokeDasharray={style.dash || undefined}
      />
    </svg>
  )
}
