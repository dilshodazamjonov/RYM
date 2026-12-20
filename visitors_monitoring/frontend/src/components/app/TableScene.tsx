import { cn } from '@/lib/utils'
import type { TableState } from '@/domain/events'

/**
 * Top-down ILLUSTRATION of a table (not camera footage). Guests and dishes are
 * drawn from the projected table state. Guests get up and leave over 600 ms; dishes fade in
 * 200 ms (reduced motion: instant, see index.css).
 */
interface TableSceneProps {
  state: TableState
  /** False before the table's first observation (no camera-off symbol then). */
  observed?: boolean
  /** True only for an explicit camera dropout. */
  cameraLost?: boolean
  /** Frame accent: 'check' while a request is open, 'progress' when taken, etc. */
  accent: 'good' | 'check' | 'progress' | 'unknown' | 'free'
  /**
   * Stage 8B.2: an employee marked the table cleaned. The drawing clears the dishes even while the
   * camera still reports the table dirty; the camera's data is not changed.
   */
  staffCleared?: boolean
  /** An open cleaning request: an amber ring around the table. */
  highlight?: boolean
  className?: string
}

const ACCENT: Record<TableSceneProps['accent'], string> = {
  good: '#b2f0cd',
  free: '#b2f0cd',
  check: '#ffbc75',
  progress: '#c9c2f5',
  unknown: '#c3ccd0',
}

function Plate({ x, y }: { x: number; y: number }) {
  return (
    <g transform={`translate(${x} ${y})`}>
      <circle cx="2" cy="4" r="48" fill="#a18770" opacity="0.55" />
      <circle r="48" fill="#f6f6f2" />
      <circle r="37" fill="#e6e8df" stroke="#c5cabf" strokeWidth="2" />
      <path d="M-17 -17l14 9-7 19-14-9Z" fill="#d28548" />
      <circle cx="15" cy="-3" r="6" fill="#bf6538" />
      <circle cx="6" cy="4" r="5" fill="#789356" />
      <circle cx="-6" cy="19" r="3" fill="#bd763b" />
      <path d="M-21 23L27 -14m-3-4 7-4m-2 8 6-4" stroke="#fdfefa" strokeWidth="5" strokeLinecap="round" />
    </g>
  )
}

function Cup({ x, y }: { x: number; y: number }) {
  return (
    <g transform={`translate(${x} ${y})`}>
      <circle cx="5" cy="6" r="23" fill="#a38769" opacity="0.55" />
      <circle cx="22" r="8" fill="none" stroke="#f9f9f6" strokeWidth="6" />
      <circle r="22" fill="#fbfcf6" />
      <circle r="16" fill="#72503c" />
    </g>
  )
}

function Chair({ x, y, deg, guest, tone }: { x: number; y: number; deg: number; guest: boolean; tone: string }) {
  return (
    <g transform={`translate(${x} ${y}) rotate(${deg})`}>
      <rect x="-64" y="-33" width="128" height="98" rx="25" fill="#856a54" stroke="#8c765b" strokeWidth="4" />
      <rect x="-53" y="-26" width="106" height="80" rx="21" fill="#416e65" />
      <rect x="-58" y="-39" width="116" height="18" rx="7" fill="#284c45" />
      {/* Leaving guests stand up and step away from the table (outward in chair space). */}
      <g className="scene-guest" style={{ opacity: guest ? 1 : 0, transform: guest ? 'translateY(0px)' : 'translateY(-70px)' }}>
        <rect x="-62" y="-31" width="124" height="78" rx="34" fill={tone} />
        <circle cy="-10" r="35" fill="#44362e" />
      </g>
    </g>
  )
}

function Leaves({ x, y, scale }: { x: number; y: number; scale: number }) {
  const leaves = ['#679480', '#88ad8d', '#3c7861']
  return (
    <g transform={`translate(${x} ${y}) scale(${scale})`}>
      <circle r="20" fill="#efe6d5" stroke="#cdbea8" strokeWidth="2" />
      <circle r="15" fill="#b4b09b" />
      {Array.from({ length: 7 }, (_, i) => (
        <path key={i} transform={`rotate(${i * 51})`} d="M0 2 Q-12 -9 0 -24Q11 -9 0 2Z" fill={leaves[i % 3]} />
      ))}
    </g>
  )
}

export function TableScene({ state, accent, className, observed = true, cameraLost = false, staffCleared = false, highlight = false }: TableSceneProps) {
  const guests = state === 'occupied'
  const dishes = (state === 'occupied' || state === 'dirty') && !staffCleared
  const unknown = state === 'unknown'
  const frame = 'M222 42h-39v39m0 272v39h39M516 42h39v39m0 272v39h-39'
  return (
    <svg viewBox="0 0 780 439" className={cn('block h-full w-full', className)} aria-hidden="true" preserveAspectRatio="xMidYMid slice">
      <defs>
        <pattern id="scene-floor" width="250" height="108" patternUnits="userSpaceOnUse" patternTransform="rotate(-20)">
          <rect width="250" height="108" fill="#d5b58f" />
          <path d="M0 0H250M0 54H250M0 0V54M139 54V108" stroke="#b7916b" strokeWidth="3" />
          <path d="M22 8h118M10 46h57M78 74h52M160 61h67M44 80h78" stroke="#ceac84" strokeLinecap="round" strokeWidth="3" />
        </pattern>
      </defs>
      <rect width="780" height="439" fill="url(#scene-floor)" />
      <Chair x={369} y={55} deg={0} guest={false} tone="#c4a07a" />
      <Chair x={369} y={389} deg={180} guest={false} tone="#c4a07a" />
      <Chair x={174} y={218} deg={-90} guest={guests} tone="#d19c65" />
      <Chair x={564} y={218} deg={90} guest={guests} tone="#9dabc4" />
      <circle cx="371" cy="231" r="155" fill="#8a6349" />
      <circle cx="369" cy="219" r="155" fill="#c99b71" stroke="#936342" strokeWidth="2" />
      <circle cx="369" cy="219" r="148" fill="#e9cda6" stroke="#f5e2c2" strokeWidth="5" />
      <g className="scene-fade" style={{ opacity: highlight ? 1 : 0 }} data-highlight={highlight || undefined}>
        <circle cx="369" cy="219" r="166" fill="none" stroke="#ffbc75" strokeWidth="9" />
        {highlight && <circle cx="369" cy="219" r="166" fill="none" stroke="#ffbc75" strokeWidth="6" className="scene-pulse" />}
      </g>
      <g className="scene-fade" style={{ opacity: dishes ? 1 : 0 }} data-dishes={dishes ? 'shown' : 'cleared'}>
        <Plate x={293} y={199} />
        <Plate x={444} y={238} />
        <Cup x={347} y={314} />
        <Cup x={400} y={129} />
        <rect x="339" y="223" width="16" height="20" rx="3" fill="#e9b264" />
        <circle cx="357" cy="252" r="3" fill="#bf6538" />
      </g>
      <Leaves x={716} y={376} scale={1} />
      <Leaves x={715} y={344} scale={1.5} />
      <Leaves x={752} y={412} scale={1.9} />
      <path d={frame} stroke="#152f2d" strokeWidth="8" fill="none" strokeLinecap="round" />
      <path d={frame} stroke={ACCENT[accent]} strokeWidth="4" fill="none" strokeLinecap="round" className="scene-stroke" />
      <g className="scene-fade" style={{ opacity: unknown ? 1 : 0 }}>
        <rect width="780" height="439" fill="#e3e8eb" opacity="0.82" />
        <path
          opacity={observed && cameraLost ? 1 : 0}
          transform="translate(354 186) scale(2.6)"
          d="M3 3l18 18M10.6 5.1A10 10 0 0 1 22 12a14 14 0 0 1-2.2 3M6.6 6.6A14 14 0 0 0 2 12s4 7 10 7a9 9 0 0 0 5.4-1.6"
          stroke="#3d5963"
          strokeWidth="1.6"
          fill="none"
          strokeLinecap="round"
        />
      </g>
    </svg>
  )
}
