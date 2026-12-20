/**
 * Product page (the bare address): what RYM does, how it works and real computer-vision output,
 * then "Try it out" → the workspace choice (#/start). No pricing, testimonials or performance
 * claims. The two excerpts are derived from the MEVA dataset (CC BY 4.0) and served with the
 * deployment, not from Git; without them the posters and captions still explain the product.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowRight, Armchair, BarChart3, BellRing, ChartSpline, Cctv, CheckCheck, Footprints, ListChecks, Map as MapIcon, Maximize, Pause, Play, ScanEye, Timer } from 'lucide-react'
import { cn } from '@/lib/utils'

const MEDIA = '/local-media/'
const TABLES = { video: `${MEDIA}rym_tables_g421_1650_180-198s.mp4`, poster: `${MEDIA}rym_tables_g421_1650_180-198s.jpg` }
const MOVEMENT = { video: `${MEDIA}rym_movement_g421_D_206-224s.mp4`, poster: `${MEDIA}rym_movement_g421_D_206-224s.jpg` }
const START = '#/start'

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    const q = window.matchMedia('(prefers-reduced-motion: reduce)')
    const on = () => setReduced(q.matches)
    q.addEventListener('change', on)
    return () => q.removeEventListener('change', on)
  }, [])
  return reduced
}

function TryButton({ className, inverted = false }: { className?: string; inverted?: boolean }) {
  return (
    <a
      href={START}
      data-testid="try-it-out"
      className={cn(
        'inline-flex h-12 items-center justify-center gap-2 rounded-xl px-6 text-[16px] font-semibold transition-colors duration-150 focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none',
        inverted ? 'bg-white text-primary hover:bg-white/90' : 'bg-primary text-primary-foreground hover:bg-primary/90',
        className,
      )}
    >
      Try it out
      <ArrowRight aria-hidden="true" className="size-[18px]" />
    </a>
  )
}

/* ------------------------------------------------------------------ how it works */

function Step({ icon: Icon, title, text, hang = false }: { icon: typeof Cctv; title: string; text: string; hang?: boolean }) {
  const label = (
    <span className={cn('flex flex-col gap-1 text-center', hang && 'absolute top-[calc(100%+14px)] left-1/2 w-[190px] -translate-x-1/2')}>
      <span className="text-[17px] leading-snug font-bold tracking-[-0.01em]">{title}</span>
      <span className="text-[14px] leading-snug text-muted-foreground">{text}</span>
    </span>
  )
  return (
    <div className={cn('flex flex-col items-center gap-3', hang && 'relative')} data-testid="flow-step">
      <span className="grid size-16 place-items-center rounded-2xl border bg-card text-brand shadow-[0_1px_0_rgba(21,47,45,0.04)]">
        <Icon aria-hidden="true" className="size-7" strokeWidth={1.75} />
      </span>
      {label}
    </div>
  )
}

/** A connector with a slowly flowing dash (static under reduced motion). */
function Connector({ vertical = false, className }: { vertical?: boolean; className?: string }) {
  return vertical ? (
    <svg viewBox="0 0 12 44" className={cn('h-11 w-3', className)} aria-hidden="true">
      <line x1="6" y1="0" x2="6" y2="36" className="rym-flow" stroke="var(--brand)" strokeWidth="2" strokeDasharray="4 5" strokeLinecap="round" />
      <path d="M1.5 34 L6 41 L10.5 34" fill="none" stroke="var(--brand)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ) : (
    <svg viewBox="0 0 64 12" className={cn('h-3 w-full', className)} preserveAspectRatio="none" aria-hidden="true">
      <line x1="0" y1="6" x2="56" y2="6" className="rym-flow" stroke="var(--brand)" strokeWidth="2" strokeDasharray="4 5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <path d="M55 1.5 L62 6 L55 10.5" fill="none" stroke="var(--brand)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

/** Desktop: one line from the insights splits to the two workspaces (centres at 25 % and 75 %). */
function Fork() {
  return (
    <svg viewBox="0 0 80 200" preserveAspectRatio="none" className="h-full w-full" aria-hidden="true">
      <path d="M0 100 H26 C40 100 40 50 54 50 H74" fill="none" className="rym-flow" stroke="var(--brand)" strokeWidth="2" strokeDasharray="4 5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <path d="M0 100 H26 C40 100 40 150 54 150 H74" fill="none" className="rym-flow" stroke="var(--brand)" strokeWidth="2" strokeDasharray="4 5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <circle cx="3" cy="100" r="3" fill="var(--brand)" />
    </svg>
  )
}

function Branch({ icon: Icon, role, items, testId }: { icon: typeof Cctv; role: string; items: [typeof Cctv, string][]; testId: string }) {
  return (
    <div className="flex flex-col gap-3 rounded-2xl border bg-card p-5" data-testid={testId}>
      <p className="flex items-center gap-2.5">
        <span className="grid size-9 place-items-center rounded-xl bg-secondary text-brand">
          <Icon aria-hidden="true" className="size-[18px]" />
        </span>
        <span className="text-[13px] font-bold tracking-[0.12em] uppercase">{role}</span>
      </p>
      <ul className="flex flex-col gap-2">
        {items.map(([ItemIcon, label]) => (
          <li key={label} className="flex items-center gap-2.5 text-[15px]">
            <ItemIcon aria-hidden="true" className="size-4 shrink-0 text-brand" />
            {label}
          </li>
        ))}
      </ul>
    </div>
  )
}

const STAFF_ITEMS: [typeof Cctv, string][] = [
  [BellRing, 'Cleaning notifications'],
  [Armchair, 'Table identification'],
  [CheckCheck, 'Task completion'],
]
const MANAGER_ITEMS: [typeof Cctv, string][] = [
  [Footprints, 'Visitor activity'],
  [MapIcon, 'Spatial heatmaps'],
  [Timer, 'Staff performance'],
]

const STEPS: { icon: typeof Cctv; title: string; text: string }[] = [
  { icon: Cctv, title: 'Existing CCTV cameras', text: 'The cameras already on your ceiling' },
  { icon: ScanEye, title: 'Computer vision analysis', text: 'People and tables, frame by frame' },
  { icon: ChartSpline, title: 'Operational insights', text: 'Events, states and trends' },
]

function HowItWorks() {
  const [camera, vision, insights] = STEPS.map((s) => <Step key={s.title} {...s} />)
  // Desktop: labels hang below the icons, so icons, arrows and the fork share one centre line.
  const [cameraD, visionD, insightsD] = STEPS.map((s) => <Step key={s.title} {...s} hang />)
  const branches = (
    <>
      <Branch icon={ListChecks} role="Staff" items={STAFF_ITEMS} testId="flow-staff" />
      <Branch icon={BarChart3} role="Manager" items={MANAGER_ITEMS} testId="flow-manager" />
    </>
  )
  return (
    <div data-testid="how-diagram">
      {/* Desktop: left to right, splitting into the two workspaces. */}
      <div className="hidden grid-cols-[1fr_minmax(40px,64px)_1fr_minmax(40px,64px)_1fr_80px_minmax(250px,1.3fr)] items-center pb-6 lg:grid">
        {cameraD}
        <Connector />
        {visionD}
        <Connector />
        {insightsD}
        <div className="h-full self-stretch py-[12%]">
          <Fork />
        </div>
        <div className="flex flex-col gap-5">{branches}</div>
      </div>
      {/* Phone and tablet: top to bottom. */}
      <div className="flex flex-col items-center lg:hidden">
        {camera}
        <Connector vertical className="my-2" />
        {vision}
        <Connector vertical className="my-2" />
        {insights}
        <Connector vertical className="my-2" />
        <div className="grid w-full max-w-[640px] gap-4 sm:grid-cols-2">{branches}</div>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ videos */

function DemoVideo({ src, poster, label, testId }: { src: string; poster: string; label: string; testId: string }) {
  const video = useRef<HTMLVideoElement>(null)
  const frame = useRef<HTMLDivElement>(null)
  const userPaused = useRef(false)
  const [playing, setPlaying] = useState(false)
  const reduced = usePrefersReducedMotion()

  // Lazy: nothing is downloaded until the clip is on screen. It plays while at least half of it is
  // visible (never with reduced motion, never after the viewer paused it) and pauses off screen.
  useEffect(() => {
    const v = video.current
    const el = frame.current
    if (!v || !el) return
    const io = new IntersectionObserver(
      ([e]) => {
        if (!e) return
        if (e.intersectionRatio >= 0.5) {
          if (!reduced && !userPaused.current && v.paused) void v.play().catch(() => {})
        } else if (!v.paused) v.pause()
      },
      { threshold: [0, 0.5] },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [reduced])

  useEffect(() => {
    const v = video.current
    if (!v) return
    // Native controls only in fullscreen, where the custom buttons are not shown.
    const onFs = () => {
      v.controls = document.fullscreenElement === v
    }
    document.addEventListener('fullscreenchange', onFs)
    return () => document.removeEventListener('fullscreenchange', onFs)
  }, [])

  const toggle = () => {
    const v = video.current
    if (!v) return
    if (v.paused) {
      userPaused.current = false
      void v.play().catch(() => {})
    } else {
      userPaused.current = true
      v.pause()
    }
  }
  const fullscreen = () => {
    const v = video.current as (HTMLVideoElement & { webkitEnterFullscreen?: () => void }) | null
    if (!v) return
    if (v.requestFullscreen) void v.requestFullscreen().catch(() => v.webkitEnterFullscreen?.())
    else v.webkitEnterFullscreen?.()
  }

  return (
    <div ref={frame} className="group relative overflow-hidden rounded-2xl border bg-[#0f1a19]" style={{ aspectRatio: '1280 / 714' }}>
      <video
        ref={video}
        src={src}
        poster={poster}
        muted
        loop
        playsInline
        preload="none"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        className="absolute inset-0 size-full object-contain"
        aria-label={label}
        data-testid={testId}
      />
      <div className="pointer-events-none absolute inset-x-0 bottom-0 flex items-center justify-between gap-2 bg-gradient-to-t from-black/55 to-transparent p-3 pt-10">
        <button
          type="button"
          onClick={toggle}
          className="pointer-events-auto grid size-10 place-items-center rounded-full bg-white/90 text-primary transition-colors hover:bg-white focus-visible:ring-3 focus-visible:ring-white/60 focus-visible:outline-none"
          aria-label={playing ? `Pause ${label}` : `Play ${label}`}
          data-testid={`${testId}-toggle`}
        >
          {playing ? <Pause aria-hidden="true" className="size-[18px]" /> : <Play aria-hidden="true" className="ml-0.5 size-[18px]" />}
        </button>
        <button
          type="button"
          onClick={fullscreen}
          className="pointer-events-auto grid size-10 place-items-center rounded-full bg-black/45 text-white transition-colors hover:bg-black/65 focus-visible:ring-3 focus-visible:ring-white/60 focus-visible:outline-none"
          aria-label={`Show ${label} full screen`}
        >
          <Maximize aria-hidden="true" className="size-[18px]" />
        </button>
      </div>
    </div>
  )
}

function VideoBlock({ title, text, detail, children }: { title: string; text: string; detail: string; children: ReactNode }) {
  return (
    <figure className="flex min-w-0 flex-col gap-4">
      {children}
      <figcaption className="flex flex-col gap-1.5">
        <span className="text-[21px] font-bold tracking-[-0.02em]">{title}</span>
        <span className="text-[16px] leading-relaxed text-muted-foreground">{text}</span>
        <span className="text-[13px] text-muted-foreground/90">{detail}</span>
      </figcaption>
    </figure>
  )
}

/* ------------------------------------------------------------------ page */

export function LandingPage() {
  const how = useRef<HTMLElement>(null)
  useEffect(() => {
    document.title = 'RYM'
  }, [])
  const seeHow = () => how.current?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
  return (
    <div className="min-h-dvh bg-background text-foreground" data-testid="landing">
      <header className="mx-auto flex h-16 max-w-[1200px] items-center justify-between px-5 sm:px-8">
        <span className="text-[26px] leading-none font-black tracking-[-0.06em]" translate="no">
          RYM
        </span>
        <a href={START} className="rounded-lg px-3 py-2 text-[15px] font-semibold text-brand transition-colors hover:bg-secondary">
          Try it out
        </a>
      </header>

      <main>
        {/* A · Hero */}
        <section className="mx-auto grid max-w-[1200px] items-center gap-10 px-5 pt-8 pb-20 sm:px-8 lg:grid-cols-[1.05fr_1fr] lg:gap-14 lg:pt-16 lg:pb-28" data-testid="hero">
          <div className="flex flex-col gap-6 motion-safe:animate-in motion-safe:fade-in motion-safe:slide-in-from-bottom-2 motion-safe:duration-500">
            <p className="text-[56px] leading-none font-black tracking-[-0.07em] text-brand sm:text-[72px]" translate="no">
              RYM
            </p>
            <h1 className="max-w-[16ch] text-[38px] leading-[1.06] font-bold tracking-[-0.045em] text-balance sm:text-[52px]">
              Turn your restaurant cameras into operational insights.
            </h1>
            <p className="max-w-[36rem] text-[18px] leading-relaxed text-muted-foreground">
              Understand customer movement, monitor table activity and help your staff respond faster using existing restaurant cameras.
            </p>
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <TryButton />
              <button
                type="button"
                onClick={seeHow}
                className="inline-flex h-12 items-center gap-2 rounded-xl px-4 text-[16px] font-semibold text-foreground transition-colors hover:bg-secondary focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
                data-testid="see-how"
              >
                See how it works
                <ArrowDown aria-hidden="true" className="size-[18px]" />
              </button>
            </div>
          </div>
          <figure className="flex flex-col gap-3 motion-safe:animate-in motion-safe:fade-in motion-safe:duration-700">
            <div className="overflow-hidden rounded-2xl border bg-[#0f1a19] shadow-[0_24px_60px_-30px_rgba(21,47,45,0.45)]" style={{ aspectRatio: '1280 / 714' }}>
              <img src={TABLES.poster} alt="Café camera frame with each table outlined and labelled occupied or clear by RYM" className="size-full object-cover" fetchPriority="high" />
            </div>
            <figcaption className="text-[13px] text-muted-foreground">Real output: each table outlined and labelled from a café camera.</figcaption>
          </figure>
        </section>

        {/* B · How it works */}
        <section ref={how} id="how-it-works" className="scroll-mt-6 border-y bg-card/60" aria-labelledby="how-title">
          <div className="mx-auto flex max-w-[1200px] flex-col gap-12 px-5 py-20 sm:px-8 lg:py-24">
            <div className="flex max-w-[40rem] flex-col gap-3">
              <h2 id="how-title" className="text-[32px] leading-tight font-bold tracking-[-0.035em] sm:text-[40px]">
                How it works
              </h2>
              <p className="text-[17px] leading-relaxed text-muted-foreground">
                RYM watches the video your cameras already record and turns it into two connected workspaces: one for the floor team, one for the manager.
              </p>
            </div>
            <HowItWorks />
          </div>
        </section>

        {/* C · See RYM in action */}
        <section className="mx-auto flex max-w-[1200px] flex-col gap-10 px-5 py-20 sm:px-8 lg:py-24" aria-labelledby="action-title" data-testid="in-action">
          <div className="flex max-w-[44rem] flex-col gap-3">
            <h2 id="action-title" className="text-[32px] leading-tight font-bold tracking-[-0.035em] sm:text-[40px]">
              See RYM in action
            </h2>
            <p className="text-[17px] leading-relaxed text-muted-foreground">Real computer-vision output from RYM's pipelines on recorded café footage.</p>
          </div>
          <div className="grid gap-10 lg:grid-cols-2 lg:gap-8">
            <VideoBlock
              title="Table detection"
              text="Identify individual tables and monitor changes in their occupancy throughout the day."
              detail="18-second excerpt · each outline shows the camera's current reading for that table: occupied, clear or unknown."
            >
              <DemoVideo src={TABLES.video} poster={TABLES.poster} label="Table detection sample" testId="video-tables" />
            </VideoBlock>
            <VideoBlock
              title="Customer movement"
              text="Track movement across the restaurant, understand entrance activity and identify frequently visited areas."
              detail="18-second excerpt with an entrance crossing · anonymous person detection and tracking; no facial recognition or identification."
            >
              <DemoVideo src={MOVEMENT.video} poster={MOVEMENT.poster} label="Customer movement sample" testId="video-movement" />
            </VideoBlock>
          </div>
          <p className="max-w-[60rem] text-[13px] leading-relaxed text-muted-foreground" data-testid="attribution">
            Footage:{' '}
            <a className="underline underline-offset-2 hover:text-foreground" href="https://mevadata.org/" target="_blank" rel="noreferrer">
              MEVA dataset
            </a>{' '}
            (Multiview Extended Video with Activities), Kitware Inc. and IARPA, licensed under{' '}
            <a className="underline underline-offset-2 hover:text-foreground" href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">
              CC BY 4.0
            </a>
            . Changes: excerpts trimmed, scaled and re-encoded; the table clip's status line was cropped away. Table outlines, labels and person boxes were drawn by RYM's
            computer-vision pipelines.
          </p>
        </section>

        {/* D · Try RYM */}
        <section className="bg-primary text-primary-foreground" aria-labelledby="try-title" data-testid="try-section">
          <div className="mx-auto flex max-w-[1200px] flex-col items-start gap-6 px-5 py-16 sm:px-8 lg:flex-row lg:items-center lg:justify-between lg:py-20">
            <div className="flex max-w-[40rem] flex-col gap-3">
              <h2 id="try-title" className="text-[30px] leading-tight font-bold tracking-[-0.035em] sm:text-[36px]">
                Try RYM
              </h2>
              <p className="text-[17px] leading-relaxed text-primary-foreground/80">
                Explore RYM through recorded restaurant activity and an interactive cleaning workflow. No camera connection is required.
              </p>
            </div>
            <TryButton inverted />
          </div>
        </section>
      </main>

      <footer className="mx-auto flex max-w-[1200px] flex-wrap items-center justify-between gap-3 px-5 py-8 text-[13px] text-muted-foreground sm:px-8">
        <span className="text-[18px] leading-none font-black tracking-[-0.06em] text-foreground" translate="no">
          RYM
        </span>
        <span>Sample footage: MEVA dataset, CC BY 4.0.</span>
      </footer>
    </div>
  )
}
