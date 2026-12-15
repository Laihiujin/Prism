"use client"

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
import { BarChart3 } from "lucide-react"

import { AggregatedChartBucket, ChartVisualMode } from "../types"
import { formatCompactNumber, formatExactNumber } from "../lib/analytics-metrics"

interface AnalyticsChartProps {
  data: AggregatedChartBucket[]
  dataKey: "playCount" | "likeCount" | "commentCount" | "collectCount" | "videoCount"
  title: string
  unit?: string
  visualMode?: ChartVisualMode
}

interface CustomTooltipProps {
  active?: boolean
  payload?: Array<{ payload: AggregatedChartBucket; value: number }>
  dataKey: AnalyticsChartProps["dataKey"]
  title: string
  unit: string
}

function ChartTooltipContent({ active, payload, dataKey, title, unit }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null
  const bucket = payload[0]?.payload
  if (!bucket) return null

  return (
    <div className="min-w-[190px] border border-border bg-black/95 px-3 py-2.5 text-xs shadow-2xl">
      <div className="mb-2 flex items-center justify-between gap-3 border-b border-border/70 pb-1.5">
        <span className="font-terminal text-[11px] font-medium text-foreground">
          {bucket.fullLabel}
        </span>
        <span className="font-terminal text-[10px] tabular-nums text-muted-foreground">
          {bucket.videoCount} 条作品
        </span>
      </div>

      <div className="flex items-baseline justify-between gap-4 py-0.5">
        <span className="text-muted-foreground">{title}</span>
        <span className="font-terminal text-sm font-semibold tabular-nums text-foreground">
          {formatExactNumber(bucket[dataKey])}
          {unit ? <span className="ml-0.5 text-[10px] font-normal text-muted-foreground">{unit}</span> : null}
        </span>
      </div>

      <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 border-t border-border/60 pt-2 text-[11px] tabular-nums">
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">播放</span>
          <span className="text-foreground/90">
            {bucket.playsCoveredCount > 0 ? formatCompactNumber(bucket.playCount) : "未取得"}
          </span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">点赞</span>
          <span className="text-foreground/90">{formatCompactNumber(bucket.likeCount)}</span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">评论</span>
          <span className="text-foreground/90">{formatCompactNumber(bucket.commentCount)}</span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">收藏</span>
          <span className="text-foreground/90">{formatCompactNumber(bucket.collectCount)}</span>
        </div>
      </div>
    </div>
  )
}

export function AnalyticsChart({
  data,
  dataKey = "playCount",
  title = "数据",
  unit = "",
  visualMode = "area",
}: AnalyticsChartProps) {
  if (!data || data.length === 0) {
    return (
      <div className="flex h-[320px] items-center justify-center border border-dashed border-border bg-black/40">
        <div className="space-y-2 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center border border-border bg-card">
            <BarChart3 className="h-5 w-5 text-muted-foreground" />
          </div>
          <p className="text-sm font-medium text-foreground/80">暂无趋势数据</p>
          <p className="text-xs text-muted-foreground">请尝试调整时间范围、平台或账号筛选条件</p>
        </div>
      </div>
    )
  }

  const formatAxisValue = (value: number) => {
    if (value >= 100000000) return `${(value / 100000000).toFixed(1)}亿`
    if (value >= 10000) return `${(value / 10000).toFixed(1)}w`
    if (value >= 1000) return `${(value / 1000).toFixed(1)}k`
    return String(value)
  }

  const commonAxis = (
    <>
      <CartesianGrid strokeDasharray="2 4" stroke="rgba(255,255,255,0.08)" vertical={false} />
      <XAxis
        dataKey="label"
        stroke="rgba(255,255,255,0.45)"
        fontSize={11}
        tickLine={false}
        axisLine={{ stroke: "rgba(255,255,255,0.14)" }}
        dy={6}
        minTickGap={26}
      />
      <YAxis
        stroke="rgba(255,255,255,0.45)"
        fontSize={11}
        tickLine={false}
        axisLine={false}
        tickFormatter={formatAxisValue}
        width={54}
        domain={[0, "auto"]}
      />
      <Tooltip
        cursor={{ stroke: "rgba(255,255,255,0.28)", strokeWidth: 1, fill: "rgba(255,255,255,0.04)" }}
        content={<ChartTooltipContent dataKey={dataKey} title={title} unit={unit} />}
      />
    </>
  )

  const effectiveMode: ChartVisualMode = data.length <= 1 ? "bar" : visualMode

  return (
    <div className="h-[320px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        {effectiveMode === "bar" ? (
          <BarChart data={data} margin={{ top: 10, right: 12, left: 0, bottom: 2 }}>
            {commonAxis}
            <Bar
              dataKey={dataKey}
              fill="rgba(255,255,255,0.88)"
              maxBarSize={28}
              animationDuration={450}
            />
          </BarChart>
        ) : (
          <AreaChart data={data} margin={{ top: 10, right: 12, left: 0, bottom: 2 }}>
            <defs>
              <linearGradient id={`prism-area-${dataKey}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#ffffff" stopOpacity={0.22} />
                <stop offset="100%" stopColor="#ffffff" stopOpacity={0.01} />
              </linearGradient>
            </defs>
            {commonAxis}
            <Area
              type="monotone"
              dataKey={dataKey}
              stroke="#ffffff"
              strokeWidth={1.75}
              fill={`url(#prism-area-${dataKey})`}
              dot={data.length <= 16 ? { r: 2.5, fill: "#000000", stroke: "#ffffff", strokeWidth: 1.5 } : false}
              activeDot={{
                r: 4.5,
                strokeWidth: 2,
                stroke: "#ffffff",
                fill: "#000000",
              }}
              animationDuration={450}
            />
          </AreaChart>
        )}
      </ResponsiveContainer>
    </div>
  )
}
