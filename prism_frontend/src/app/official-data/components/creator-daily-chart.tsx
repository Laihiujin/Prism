"use client"

import { useMemo, useState } from "react"
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"
import { BarChart2, BarChart3, LineChart as LineChartIcon } from "lucide-react"

import { cn } from "@/lib/utils"
import { DailyTelemetryPoint, formatCompact, formatExact } from "../types"

type DailyMetricKey =
  | "views"
  | "likes"
  | "comments"
  | "favorites"
  | "shares"
  | "netFollowers"
  | "profileVisits"

const DAILY_METRICS: Array<{ key: DailyMetricKey; label: string }> = [
  { key: "views", label: "日播放/阅读" },
  { key: "likes", label: "日点赞" },
  { key: "favorites", label: "日收藏" },
  { key: "comments", label: "日评论" },
  { key: "shares", label: "日分享" },
  { key: "netFollowers", label: "净增粉丝" },
  { key: "profileVisits", label: "主页访问" },
]

interface TooltipPayloadItem {
  payload: DailyTelemetryPoint
}

function DailyTooltip({
  active,
  payload,
  metric,
  label,
}: {
  active?: boolean
  payload?: TooltipPayloadItem[]
  metric: DailyMetricKey
  label: string
}) {
  if (!active || !payload || !payload.length) return null
  const pt = payload[0].payload
  return (
    <div className="min-w-[210px] border border-border bg-black/95 px-3 py-2.5 text-xs shadow-2xl">
      <div className="mb-1.5 flex items-center justify-between gap-3 border-b border-border/70 pb-1.5">
        <span className="font-terminal font-medium text-foreground">{pt.statDate}</span>
        <span className="font-terminal text-[10px] text-muted-foreground">
          {pt.accountsReporting > 0 ? `${pt.accountsReporting} 账号上报` : "无同步日报"}
        </span>
      </div>
      <div className="flex items-baseline justify-between gap-4 py-0.5">
        <span className="text-muted-foreground">{label}</span>
        <span className="font-terminal text-sm font-semibold tabular-nums text-foreground">
          {formatExact(pt[metric])}
        </span>
      </div>
      <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 border-t border-border/60 pt-2 font-terminal text-[10px] tabular-nums">
        <div className="flex justify-between gap-2">
          <span className="text-muted-foreground">播放/阅读</span>
          <span className="text-foreground/90">{formatCompact(pt.views)}</span>
        </div>
        <div className="flex justify-between gap-2">
          <span className="text-muted-foreground">点赞</span>
          <span className="text-foreground/90">{formatCompact(pt.likes)}</span>
        </div>
        <div className="flex justify-between gap-2">
          <span className="text-muted-foreground">净增粉丝</span>
          <span className="text-foreground/90">
            {pt.netFollowers > 0 ? `+${pt.netFollowers}` : pt.netFollowers}
          </span>
        </div>
        <div className="flex justify-between gap-2">
          <span className="text-muted-foreground">累计粉丝</span>
          <span className="text-foreground/90">
            {pt.followersTotal !== null ? formatCompact(pt.followersTotal) : "—"}
          </span>
        </div>
        {(pt.coinCount > 0 || pt.danmakuCount > 0) && (
          <>
            <div className="flex justify-between gap-2">
              <span className="text-muted-foreground">硬币</span>
              <span className="text-foreground/90">{formatCompact(pt.coinCount)}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span className="text-muted-foreground">弹幕</span>
              <span className="text-foreground/90">{formatCompact(pt.danmakuCount)}</span>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function formatLocalYmd(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, "0")
  const day = String(d.getDate()).padStart(2, "0")
  return `${y}-${m}-${day}`
}

function parseYmd(ymd: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(ymd)
  if (!m) return null
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
}

function buildContinuousDailySeries(data: DailyTelemetryPoint[], days: number): DailyTelemetryPoint[] {
  if (data.length === 0) return []
  const byDate = new Map<string, DailyTelemetryPoint>()
  for (const pt of data) {
    byDate.set(pt.statDate.slice(0, 10), pt)
  }
  const latestDate = parseYmd(data[data.length - 1].statDate)
  if (!latestDate) return data

  const span = Math.max(1, days)
  const result: DailyTelemetryPoint[] = []
  for (let i = span - 1; i >= 0; i--) {
    const d = new Date(latestDate.getFullYear(), latestDate.getMonth(), latestDate.getDate() - i)
    const key = formatLocalYmd(d)
    const existing = byDate.get(key)
    if (existing) {
      result.push(existing)
    } else {
      result.push({
        statDate: key,
        views: 0,
        likes: 0,
        comments: 0,
        shares: 0,
        favorites: 0,
        followersTotal: null,
        netFollowers: 0,
        newFollowers: 0,
        unfollows: 0,
        profileVisits: 0,
        publishedCount: 0,
        recommendations: 0,
        coinCount: 0,
        danmakuCount: 0,
        accountsReporting: 0,
      })
    }
  }
  return result
}

function buildUniformTicks(series: DailyTelemetryPoint[]): string[] | undefined {
  const n = series.length
  if (n <= 7) return series.map((pt) => pt.statDate)
  const targetCount = 7
  const step = (n - 1) / (targetCount - 1)
  const ticks: string[] = []
  const seen = new Set<string>()
  for (let i = 0; i < targetCount; i++) {
    const idx = i === targetCount - 1 ? n - 1 : Math.round(i * step)
    const key = series[idx]?.statDate
    if (key && !seen.has(key)) {
      seen.add(key)
      ticks.push(key)
    }
  }
  return ticks
}

export function CreatorDailyChart({
  data,
  loading,
  days,
  onDaysChange,
  onOpenSetup,
}: {
  data: DailyTelemetryPoint[]
  loading: boolean
  days: number
  onDaysChange: (days: number) => void
  onOpenSetup: () => void
}) {
  const [metric, setMetric] = useState<DailyMetricKey>("views")
  const [mode, setMode] = useState<"area" | "bar">("area")

  const chartData = useMemo(() => buildContinuousDailySeries(data, days), [data, days])
  const xTicks = useMemo(() => buildUniformTicks(chartData), [chartData])

  const metricLabel = DAILY_METRICS.find((m) => m.key === metric)?.label || "数据"
  const totalVal = chartData.reduce((sum, pt) => sum + (pt[metric] || 0), 0)
  const peakVal = chartData.length > 0 ? Math.max(...chartData.map((pt) => pt[metric] || 0)) : 0

  const formatAxis = (v: number) => {
    if (Math.abs(v) >= 10000) return `${(v / 10000).toFixed(1)}w`
    if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(1)}k`
    return String(v)
  }

  return (
    <section className="border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div>
          <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
            创作者中心日级运营趋势 · {metricLabel}
          </h2>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            近 {days} 天累计{" "}
            <span className="font-terminal tabular-nums text-foreground">{formatExact(totalVal)}</span> · 单日峰值{" "}
            <span className="font-terminal tabular-nums text-foreground">{formatExact(peakVal)}</span> · 有数据{" "}
            {data.length}/{days} 天
            {chartData.length > 0 && (
              <>
                {" "}
                · {chartData[0].statDate.slice(5)} ~ {chartData[chartData.length - 1].statDate.slice(5)}
              </>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap items-center border border-border bg-black p-0.5">
            {DAILY_METRICS.map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => setMetric(item.key)}
                className={cn(
                  "px-2 py-1 text-[10px] font-medium transition-colors",
                  metric === item.key
                    ? "bg-primary text-black"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {item.label}
              </button>
            ))}
          </div>

          <div className="flex items-center border border-border bg-black p-0.5">
            {[7, 30, 90, 180].map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => onDaysChange(d)}
                className={cn(
                  "px-2 py-1 font-terminal text-[10px] font-medium transition-colors",
                  days === d ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
                )}
              >
                {d === 180 ? "半年" : `${d}天`}
              </button>
            ))}
          </div>

          <div className="flex items-center border border-border bg-black p-0.5">
            <button
              type="button"
              onClick={() => setMode("area")}
              title="折线面积图"
              className={cn(
                "flex h-6 w-6 items-center justify-center transition-colors",
                mode === "area" ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
              )}
            >
              <LineChartIcon className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setMode("bar")}
              title="柱状图"
              className={cn(
                "flex h-6 w-6 items-center justify-center transition-colors",
                mode === "bar" ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
              )}
            >
              <BarChart2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      <div className="p-4">
        {loading ? (
          <div className="flex h-[280px] items-center justify-center text-xs text-muted-foreground">
            正在读取创作者中心日级报表…
          </div>
        ) : data.length === 0 ? (
          <div className="flex h-[280px] flex-col items-center justify-center gap-2.5 border border-dashed border-border bg-black/40 px-4 text-center">
            <div className="flex h-10 w-10 items-center justify-center border border-border bg-card">
              <BarChart3 className="h-5 w-5 text-muted-foreground" />
            </div>
            <p className="text-sm font-medium text-foreground/90">暂无日级运营数据</p>
            <button
              type="button"
              onClick={onOpenSetup}
              className="mt-1 border border-border bg-primary px-3 py-1.5 text-xs font-medium text-black hover:bg-primary/90"
            >
              前往采集
            </button>
          </div>
        ) : (
          <div className="h-[280px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              {mode === "bar" ? (
                <BarChart data={chartData} margin={{ top: 8, right: 10, left: 0, bottom: 2 }}>
                  <CartesianGrid strokeDasharray="2 4" stroke="rgba(255,255,255,0.08)" vertical={false} />
                  <XAxis
                    dataKey="statDate"
                    ticks={xTicks}
                    interval={0}
                    stroke="rgba(255,255,255,0.45)"
                    fontSize={11}
                    tickLine={false}
                    axisLine={{ stroke: "rgba(255,255,255,0.14)" }}
                    tickFormatter={(v) => String(v).slice(5)}
                  />
                  <YAxis
                    stroke="rgba(255,255,255,0.45)"
                    fontSize={11}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={formatAxis}
                    width={50}
                  />
                  <Tooltip
                    cursor={{ fill: "rgba(255,255,255,0.04)" }}
                    content={<DailyTooltip metric={metric} label={metricLabel} />}
                  />
                  <Bar dataKey={metric} fill="rgba(255,255,255,0.88)" maxBarSize={24} animationDuration={400} />
                </BarChart>
              ) : (
                <AreaChart data={chartData} margin={{ top: 8, right: 10, left: 0, bottom: 2 }}>
                  <defs>
                    <linearGradient id={`official-daily-${metric}`} x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#ffffff" stopOpacity={0.22} />
                      <stop offset="100%" stopColor="#ffffff" stopOpacity={0.01} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="2 4" stroke="rgba(255,255,255,0.08)" vertical={false} />
                  <XAxis
                    dataKey="statDate"
                    ticks={xTicks}
                    interval={0}
                    stroke="rgba(255,255,255,0.45)"
                    fontSize={11}
                    tickLine={false}
                    axisLine={{ stroke: "rgba(255,255,255,0.14)" }}
                    tickFormatter={(v) => String(v).slice(5)}
                  />
                  <YAxis
                    stroke="rgba(255,255,255,0.45)"
                    fontSize={11}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={formatAxis}
                    width={50}
                  />
                  <Tooltip
                    cursor={{ stroke: "rgba(255,255,255,0.3)", strokeWidth: 1 }}
                    content={<DailyTooltip metric={metric} label={metricLabel} />}
                  />
                  <Area
                    type="monotone"
                    dataKey={metric}
                    stroke="#ffffff"
                    strokeWidth={1.75}
                    fill={`url(#official-daily-${metric})`}
                    dot={chartData.length <= 16 ? { r: 2.5, fill: "#000000", stroke: "#ffffff", strokeWidth: 1.5 } : false}
                    activeDot={{ r: 4.5, stroke: "#ffffff", strokeWidth: 2, fill: "#000000" }}
                    animationDuration={400}
                  />
                </AreaChart>
              )}
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </section>
  )
}
