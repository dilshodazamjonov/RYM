import { useEffect, useMemo, useRef, useState } from 'react'
import { BarChart } from 'echarts/charts'
import { AriaComponent, GridComponent, TooltipComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { Info } from 'lucide-react'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { clockLabel, durationLabel } from '@/domain/format'
import type { ChartSeries, CounterSummary, VisitorEventSummary } from '@/domain/metrics'
import { useSession } from '@/state/session'

echarts.use([BarChart, GridComponent, TooltipComponent, AriaComponent, CanvasRenderer])

type Mode = 'entries' | 'wait' | 'tables'

export function Bars({ series, label }: { series: ChartSeries; label: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  const values = series.bins.map((b) => b.value)
  const peak = Math.max(...values)
  const peakIndex = values.indexOf(peak)
  const fmt = (v: number) => (series.unit === 'seconds' ? durationLabel(v * 1000) : String(v))

  useEffect(() => {
    if (!ref.current) return
    const instance = echarts.init(ref.current, undefined, { renderer: 'canvas' })
    chart.current = instance
    const observer = new ResizeObserver(() => instance.resize())
    observer.observe(ref.current)
    return () => {
      observer.disconnect()
      instance.dispose()
      chart.current = null
    }
  }, [])

  useEffect(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    chart.current?.setOption(
      {
        animation: !reduced,
        animationDuration: 200,
        animationDurationUpdate: 200,
        aria: { enabled: true, label: { description: label } },
        grid: { left: 44, right: 8, top: 24, bottom: 28 },
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(21,47,45,0.05)' } },
          valueFormatter: (v: unknown) => fmt(Number(v)),
          textStyle: { fontFamily: 'Inter Variable, sans-serif', color: '#152f2d' },
        },
        xAxis: {
          type: 'category',
          data: series.bins.map((b) => b.label),
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: '#53635f', fontFamily: 'Inter Variable, sans-serif', fontSize: 12 },
        },
        yAxis: {
          type: 'value',
          splitNumber: 3,
          minInterval: series.unit === 'count' ? 1 : undefined,
          axisLabel: {
            color: '#53635f',
            fontFamily: 'Inter Variable, sans-serif',
            fontSize: 12,
            formatter: (v: number) => (series.unit === 'seconds' ? durationLabel(v * 1000) : String(v)),
          },
          splitLine: { lineStyle: { color: '#dfe5e1' } },
        },
        series: [
          {
            type: 'bar',
            barMaxWidth: 48,
            data: values.map((v, i) => ({
              value: v,
              itemStyle: { color: i === peakIndex ? '#00634f' : '#c2e1d5', borderRadius: [6, 6, 0, 0] },
              label: {
                show: v > 0 || values.length <= 12,
                position: 'top',
                color: i === peakIndex ? '#00634f' : '#53635f',
                fontWeight: 700,
                fontSize: 12,
                fontFamily: 'Inter Variable, sans-serif',
                formatter: () => fmt(v),
              },
            })),
          },
        ],
      },
      true,
    )
  })

  return (
    <>
      <div ref={ref} className="h-[240px] w-full" role="img" aria-label={label} />
      {/* A table ignores the 1 px sr-only box, so the wrapper carries it. */}
      <div className="sr-only">
        <table>
        <caption>{label}</caption>
        <tbody>
          {series.bins.map((b) => (
            <tr key={b.label}>
              <th scope="row">{b.label}</th>
              <td>{fmt(b.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </>
  )
}

function CounterVisits({ counter }: { counter: CounterSummary }) {
  if (counter.status === 'unavailable') {
    return (
      <div className="flex flex-col gap-1">
        <h3 className="text-[16px] font-bold">Counter visits</h3>
        <p className="flex items-start gap-1.5 text-[13px] text-muted-foreground">
          <Info aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          Unavailable. {counter.reason}
        </p>
      </div>
    )
  }
  const none = counter.completeJourneys - counter.reachedCounter
  const pct = counter.completeJourneys > 0 ? (100 * counter.reachedCounter) / counter.completeJourneys : 0
  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-[16px] font-bold">Counter visits</h3>
        <p className="tnum text-[13px] text-muted-foreground">{counter.completeJourneys} complete journeys</p>
      </div>
      <div
        className="flex h-3 overflow-hidden rounded-full bg-[#f3d3a4]"
        role="img"
        aria-label={`${counter.reachedCounter} of ${counter.completeJourneys} complete journeys reached the counter`}
      >
        <div className="h-full rounded-full bg-brand transition-[width] duration-200" style={{ width: `${pct}%` }} />
      </div>
      <ul className="tnum flex flex-wrap gap-x-6 gap-y-1 text-[13px] text-muted-foreground">
        <li className="flex items-center gap-2">
          <span aria-hidden="true" className="size-2.5 rounded-full bg-brand" />
          {counter.reachedCounter} reached the counter
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden="true" className="size-2.5 rounded-full bg-[#e7b878]" />
          {none} with no counter visit observed
        </li>
        <li>
          {counter.incomplete} incomplete · {counter.unknown} unknown, not counted
        </li>
      </ul>
    </div>
  )
}

function VisitorEvents({ summary }: { summary: VisitorEventSummary }) {
  return (
    <div className="flex flex-col gap-2.5" data-testid="visitor-events">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-[16px] font-bold">Visitor events · camera {summary.cameraId}</h3>
        <p className="text-[13px] text-muted-foreground">Events, not people</p>
      </div>
      {summary.status === 'unavailable' ? (
        <p className="flex items-start gap-1.5 text-[13px] text-muted-foreground">
          <Info aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          {summary.reason}
        </p>
      ) : (
        <dl className="tnum grid grid-cols-2 gap-x-6 gap-y-1.5 text-[14px] sm:grid-cols-3">
          <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Entry crossings</dt><dd className="font-bold" data-testid="ve-entries">{summary.entries}</dd></div>
          <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Exit crossings</dt><dd className="font-bold" data-testid="ve-exits">{summary.exits}</dd></div>
          <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Counter interactions</dt><dd className="font-bold" data-testid="ve-counter">{summary.cashierVisitEvents}</dd></div>
          <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Tracker IDs at counter</dt><dd className="font-bold" data-testid="ve-tracks">{summary.tracksWithCashierVisit}</dd></div>
          <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Lost tracks</dt><dd className="font-bold" data-testid="ve-lost">{summary.trackLostEvents}</dd></div>
        </dl>
      )}
      <p className="text-xs text-muted-foreground">
        Counter interactions are not purchases. Lost tracks are not exits. Tracker IDs fragment, so they are not visitors. Entries minus exits is not occupancy.
      </p>
      {summary.unavailable.length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer font-semibold">{summary.unavailable.length} metrics unavailable</summary>
          <ul className="mt-1 flex flex-col gap-0.5">
            {summary.unavailable.map((u) => (
              <li key={u.metric}>
                <span className="font-semibold">{u.metric}:</span> {u.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

export function ArrivalsPanel() {
  const { metrics } = useSession()
  const [chosen, setMode] = useState<Mode | null>(null)
  const mode: Mode = chosen ?? (metrics?.entriesChart.status === 'unavailable' && metrics.tablesChart?.status === 'value' ? 'tables' : 'entries')
  const series = metrics
    ? mode === 'entries'
      ? metrics.entriesChart
      : mode === 'tables'
        ? (metrics.tablesChart ?? metrics.entriesChart)
        : metrics.queueChart
    : null
  const summary = useMemo(() => {
    if (!series || series.status !== 'value' || series.bins.length === 0) return null
    const values = series.bins.map((b) => b.value)
    const peak = Math.max(...values)
    const bin = series.bins[values.indexOf(peak)]!
    if (mode === 'tables') return `Occupied tables at the end of each ${series.binLabel} bucket; peak ${peak} from ${bin.label}.`
    if (mode === 'entries' && peak === 0) return `No entry crossings in ${series.bins.length} buckets of ${series.binLabel}.`
    return mode === 'entries'
      ? `Peak at ${bin.label} with ${peak} ${peak === 1 ? 'entry' : 'entries'} in ${series.binLabel}.`
      : `Longest mean wait at ${bin.label} was ${durationLabel(peak * 1000)}.`
  }, [series, mode])
  if (!metrics || !series) return null

  return (
    <section aria-labelledby="arrivals-title" className="flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="arrivals-title" className="text-[21px] font-bold tracking-[-0.02em]">
          {mode === 'entries' ? 'Arrivals' : mode === 'tables' ? 'Occupied tables' : 'Queue time'}
        </h2>
        <ToggleGroup
          type="single"
          variant="segment"
          size="segment"
          spacing={1}
          value={mode}
          onValueChange={(v) => v && setMode(v as Mode)}
          aria-label="Chart"
          className={metrics.tablesChart ? 'w-[330px] max-w-full' : 'w-[250px]'}
        >
          <ToggleGroupItem value="entries">Entries</ToggleGroupItem>
          <ToggleGroupItem value="wait">Queue time</ToggleGroupItem>
          {metrics.tablesChart && <ToggleGroupItem value="tables">Tables</ToggleGroupItem>}
        </ToggleGroup>
      </div>
      {series.status === 'unavailable' ? (
        <div className="flex min-h-[160px] flex-1 flex-col items-start justify-center gap-1 rounded-xl bg-muted/60 p-5">
          <p className="text-[18px] font-bold text-unknown">Unavailable</p>
          <p className="max-w-prose text-sm text-muted-foreground">{series.reason}</p>
        </div>
      ) : (
        <>
          <p className="text-[15px] text-muted-foreground">
            {summary}{' '}
            {series.provenance === 'illustrative' && <span className="text-sample">Illustrative.</span>}
            {series.provenance === 'api' && metrics.snapshotAsOfMs != null && (
              <span className="text-live">Backend API, up to {clockLabel(metrics.snapshotAsOfMs)}.</span>
            )}
          </p>
          <div className="min-h-0 flex-1">
            <Bars
              series={series}
              label={`${mode === 'entries' ? 'Entries' : mode === 'tables' ? 'Occupied tables' : 'Mean queue wait'} per ${series.binLabel}`}
            />
          </div>
        </>
      )}
      <div className="border-t pt-3">
        {metrics.visitorEvents ? <VisitorEvents summary={metrics.visitorEvents} /> : <CounterVisits counter={metrics.counter} />}
      </div>
    </section>
  )
}
