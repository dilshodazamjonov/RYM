import { useEffect, useRef } from 'react'
import { BarChart } from 'echarts/charts'
import { AriaComponent, GridComponent, MarkAreaComponent, TooltipComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { clockLabel } from '@/domain/format'
import { intervalLabel, type Trend } from '@/domain/overview'

echarts.use([BarChart, GridComponent, TooltipComponent, MarkAreaComponent, AriaComponent, CanvasRenderer])

const FONT = 'Inter Variable, sans-serif'
/** Entries (brand green), counter visits (counter orange), occupied tables (progress violet). */
const SERIES_COLOR: Record<string, string> = { Entries: '#00634f', 'Counter visits': '#d86b19', 'Occupied tables': '#514895' }

/**
 * Bars per time bucket with an axis tooltip; the busiest bucket is shaded. `atEnd`: the values are
 * states at the end of each bucket (occupied tables) rather than counts within it.
 */
export function TrendChart({ trend, label, atEnd = false }: { trend: Trend; label: string; atEnd?: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)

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
    const labels = trend.points.map((p) => p.label)
    const busy = trend.busiest === null ? null : labels[trend.busiest]!
    chart.current?.setOption(
      {
        animation: !reduced,
        animationDuration: 200,
        animationDurationUpdate: 200,
        aria: { enabled: true, label: { description: label } },
        grid: { left: 36, right: 8, top: 28, bottom: 26 },
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(21,47,45,0.05)' } },
          textStyle: { fontFamily: FONT, color: '#152f2d', fontSize: 13 },
          formatter: (params: { dataIndex: number; seriesName: string; value: number; color: string }[]) => {
            const i = params[0]?.dataIndex ?? 0
            const p = trend.points[i]
            if (!p) return ''
            const head = atEnd ? `At ${clockLabel(p.endMs)}` : intervalLabel(p.startMs, p.endMs)
            const rows = params
              .map((x) => `<div style="display:flex;gap:12px;justify-content:space-between"><span><span style="display:inline-block;width:8px;height:8px;border-radius:4px;background:${x.color};margin-right:6px"></span>${x.seriesName}</span><b>${x.value}</b></div>`)
              .join('')
            return `<div style="font-weight:600;margin-bottom:4px">${head}${i === trend.busiest ? ' · busiest' : ''}</div>${rows}`
          },
        },
        xAxis: {
          type: 'category',
          data: labels,
          axisLine: { lineStyle: { color: '#dfe5e1' } },
          axisTick: { show: false },
          axisLabel: { color: '#53635f', fontFamily: FONT, fontSize: 12, hideOverlap: true },
        },
        yAxis: {
          type: 'value',
          minInterval: 1,
          splitNumber: 3,
          axisLabel: { color: '#53635f', fontFamily: FONT, fontSize: 12 },
          splitLine: { lineStyle: { color: '#eef2ef' } },
        },
        series: trend.series.map((name, k) => ({
          name,
          type: 'bar',
          barMaxWidth: 26,
          barGap: '18%',
          itemStyle: { color: SERIES_COLOR[name] ?? '#00634f', borderRadius: [5, 5, 0, 0] },
          data: trend.points.map((p) => p.values[k]),
          ...(k === 0 && busy !== null
            ? {
                markArea: {
                  silent: true,
                  itemStyle: { color: 'rgba(0,99,79,0.07)' },
                  label: { show: true, position: 'insideTop', distance: -18, color: '#00634f', fontFamily: FONT, fontSize: 11, fontWeight: 700, formatter: 'Busiest' },
                  data: [[{ xAxis: busy }, { xAxis: busy }]],
                },
              }
            : {}),
        })),
      },
      true,
    )
  })

  return (
    <>
      <div ref={ref} className="h-[250px] w-full" role="img" aria-label={label} data-testid="trend-chart" data-busiest={trend.busiest ?? ''} />
      <div className="sr-only">
        <table>
          <caption>{label}</caption>
          <thead>
            <tr>
              <th scope="col">{atEnd ? 'At' : 'Interval'}</th>
              {trend.series.map((s) => (
                <th key={s} scope="col">
                  {s}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {trend.points.map((p) => (
              <tr key={p.startMs}>
                <th scope="row">{atEnd ? clockLabel(p.endMs) : intervalLabel(p.startMs, p.endMs)}</th>
                {p.values.map((v, k) => (
                  <td key={k}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

export default TrendChart
