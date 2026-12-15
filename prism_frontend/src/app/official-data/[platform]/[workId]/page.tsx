"use client"

import { useCallback, useEffect, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import { useParams } from "next/navigation"
import {
  ArrowLeft,
  Copy,
  ExternalLink,
  Gauge,
  RefreshCw,
  Video as VideoIcon,
} from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { useToast } from "@/components/ui/use-toast"

import { OfficialBreadcrumb } from "../../components/official-breadcrumb"
import {
  CREATOR_PLATFORM_ICONS,
  CreatorWorkDetail,
  formatCompact,
  formatExact,
} from "../../types"

const PLATFORM_LABELS: Record<string, string> = {
  douyin: "抖音",
  xiaohongshu: "小红书",
  bilibili: "B站",
  channels: "视频号",
  weibo: "微博",
  wechat: "公众号",
}

export default function OfficialWorkDiagnosticPage() {
  const params = useParams()
  const { toast } = useToast()
  const platform = String(params?.platform || "douyin").toLowerCase()
  const workId = decodeURIComponent(String(params?.workId || ""))
  const platformLabel = PLATFORM_LABELS[platform] || platform

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [detail, setDetail] = useState<CreatorWorkDetail | null>(null)

  const loadDetail = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetch(
        `/api/v1/official-data/works/${encodeURIComponent(platform)}/${encodeURIComponent(workId)}`,
        { cache: "no-store" }
      )
      const json = await res.json().catch(() => null)
      if (!res.ok || !json?.data) {
        throw new Error(json?.error || `未找到作品（HTTP ${res.status}）`)
      }
      setDetail(json.data)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setDetail(null)
    } finally {
      setLoading(false)
    }
  }, [platform, workId])

  useEffect(() => {
    void loadDetail()
  }, [loadDetail])

  const copy = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast({ title: `已复制${label}` })
    } catch {
      toast({ variant: "destructive", title: "复制失败" })
    }
  }

  const retentionSteps = detail
    ? [
        {
          label: "封面点击率 (CTR)",
          value: detail.coverCtr !== null && detail.coverCtr !== undefined ? detail.coverCtr : null,
          bench: detail.benchmarks.avgCoverCtr,
          hint: "曝光 → 点击观看转化",
        },
        {
          label: "2秒留存率",
          value:
            detail.bounceRate2s !== null && detail.bounceRate2s !== undefined
              ? Number((100 - detail.bounceRate2s).toFixed(2))
              : null,
          bench: null,
          hint:
            detail.bounceRate2s !== null && detail.bounceRate2s !== undefined
              ? `2秒跳出率 ${detail.bounceRate2s}%`
              : "创作者后台未返回 2秒跳出",
        },
        {
          label: "5秒完播率",
          value:
            detail.completionRate5s !== null && detail.completionRate5s !== undefined
              ? detail.completionRate5s
              : null,
          bench:
            detail.benchmarks.avgBounceRate5s !== null
              ? Number((100 - detail.benchmarks.avgBounceRate5s).toFixed(2))
              : null,
          hint:
            detail.bounceRate5s !== null && detail.bounceRate5s !== undefined
              ? `5秒跳出率 ${detail.bounceRate5s}%`
              : "创作者后台未返回 5秒跳出",
        },
        {
          label: "完整完播率",
          value: detail.fullPlayRate !== null ? detail.fullPlayRate : null,
          bench: detail.benchmarks.avgFullPlayRate,
          hint:
            detail.avgPlayTimeSec !== null
              ? `平均播放时长 ${detail.avgPlayTimeSec}s${detail.duration ? ` / 总长 ${detail.duration}s` : ""}`
              : "创作者后台未返回完播率",
        },
      ]
    : []

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <OfficialBreadcrumb
        items={[
          { label: `${platformLabel}创作者数据`, href: `/official-data/${encodeURIComponent(platform)}` },
          { label: detail ? (detail.title || workId).split("\n")[0].slice(0, 32) : `作品 ${workId}` },
        ]}
      />

      <PageHeader
        title="作品明细"
        icon={
          CREATOR_PLATFORM_ICONS[platform] ? (
            <Image
              src={CREATOR_PLATFORM_ICONS[platform]}
              alt={platformLabel}
              width={20}
              height={20}
              className="object-contain"
            />
          ) : undefined
        }
        description={
          detail
            ? `${detail.platformLabel} · ${detail.accountName} · 发布于 ${detail.publishedAt ? detail.publishedAt.replace("T", " ").slice(0, 19) : "—"}`
            : `作品 ID：${workId}`
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <Link href={`/official-data/${encodeURIComponent(platform)}`}>
                <ArrowLeft className="mr-1.5 h-3.5 w-3.5" />
                返回{platformLabel}工作台
              </Link>
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadDetail()}
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
              刷新
            </Button>
            {detail?.workUrl && (
              <Button asChild size="sm" className="h-8 bg-primary px-3 text-xs font-medium text-black">
                <a href={detail.workUrl} target="_blank" rel="noopener noreferrer">
                  打开原作品
                  <ExternalLink className="ml-1.5 h-3.5 w-3.5" />
                </a>
              </Button>
            )}
          </div>
        }
      />

      {loading ? (
        <div className="border border-border bg-card py-20 text-center text-xs text-muted-foreground">
          正在加载单作品深度诊断数据…
        </div>
      ) : error || !detail ? (
        <div className="border border-border bg-card px-6 py-16 text-center">
          <p className="text-sm font-medium text-foreground">{error || "未找到该作品"}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            请确认该作品已通过服务端直采同步至当前工作区。
          </p>
        </div>
      ) : (
        <>
          {/* Hero Summary + Cover */}
          <section className="grid gap-4 border border-border bg-card p-4 lg:grid-cols-[260px_1fr]">
            <div className="relative aspect-video overflow-hidden border border-border bg-black lg:aspect-[16/10]">
              {detail.coverUrl ? (
                <img
                  src={detail.coverUrl}
                  alt={detail.title}
                  referrerPolicy="no-referrer"
                  className="h-full w-full object-cover"
                />
              ) : (
                <div className="flex h-full w-full items-center justify-center text-muted-foreground/45">
                  <VideoIcon className="h-8 w-8" />
                </div>
              )}
            </div>

            <div className="flex flex-col justify-between gap-3">
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className="border-border bg-black text-[11px]">
                    {detail.platformLabel}
                  </Badge>
                  <Badge variant="outline" className="border-border bg-black font-terminal text-[10px] text-muted-foreground">
                    {detail.visibility || "公开"}
                  </Badge>
                  <Badge variant="outline" className="border-border bg-black font-terminal text-[10px] text-muted-foreground">
                    {detail.publishStatus || "已发布"}
                  </Badge>
                  <button
                    type="button"
                    onClick={() => void copy("作品 ID", detail.workId)}
                    className="ml-auto inline-flex items-center gap-1 font-terminal text-[10px] text-muted-foreground hover:text-foreground"
                  >
                    ID: {detail.workId}
                    <Copy className="h-3 w-3" />
                  </button>
                </div>
                <h2 className="text-base font-semibold leading-snug text-foreground">
                  {(detail.title || "").split("\n")[0] || detail.workId}
                </h2>
                <p className="whitespace-pre-wrap break-words text-xs leading-relaxed text-muted-foreground">
                  {detail.title || "（无文案）"}
                </p>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-2.5 font-terminal text-[11px] text-muted-foreground">
                <span>
                  账号：{detail.accountName} ({detail.publicAccountId})
                </span>
                <span>
                  入库同步：{detail.updatedAt} · 同平台基准样本 {detail.benchmarks.sampleSize} 条
                </span>
              </div>
            </div>
          </section>

          {/* 12-Cell Professional Diagnostic Bento */}
          <section className="grid grid-cols-2 gap-px border border-border bg-border sm:grid-cols-3 lg:grid-cols-6">
            {[
              {
                label: "播放 / 阅读",
                value: formatExact(detail.views),
                sub:
                  detail.benchmarks.avgViews !== null
                    ? `平台均值 ${formatCompact(detail.benchmarks.avgViews)}`
                    : undefined,
              },
              {
                label: "5秒跳出率",
                value:
                  detail.bounceRate5s !== null && detail.bounceRate5s !== undefined
                    ? `${detail.bounceRate5s}%`
                    : "待采",
                sub:
                  detail.benchmarks.avgBounceRate5s !== null
                    ? `平台均值 ${detail.benchmarks.avgBounceRate5s}%`
                    : "越低越好",
              },
              {
                label: "完整完播率",
                value: detail.fullPlayRate !== null ? `${detail.fullPlayRate}%` : "待采",
                sub:
                  detail.benchmarks.avgFullPlayRate !== null
                    ? `平台均值 ${detail.benchmarks.avgFullPlayRate}%`
                    : undefined,
              },
              {
                label: "平均播放时长",
                value: detail.avgPlayTimeSec !== null ? `${detail.avgPlayTimeSec}s` : "待采",
                sub: detail.duration ? `视频总长 ${detail.duration}s` : undefined,
              },
              {
                label: "封面点击率 CTR",
                value:
                  detail.coverCtr !== null && detail.coverCtr !== undefined ? `${detail.coverCtr}%` : "待采",
                sub:
                  detail.exposureCount !== null ? `曝光 ${formatCompact(detail.exposureCount)}` : undefined,
              },
              {
                label: "作品涨粉",
                value: detail.followCount !== null ? `+${formatExact(detail.followCount)}` : "待采",
                sub: detail.followRate !== null ? `转粉率 ${detail.followRate}%` : undefined,
              },
              { label: "点赞", value: formatExact(detail.likes) },
              { label: "评论", value: formatExact(detail.comments) },
              { label: "收藏", value: formatExact(detail.favorites) },
              { label: "分享 / 转发", value: formatExact(detail.shares) },
              {
                label: "总互动 · 互动率",
                value: formatExact(detail.interactions),
                sub: detail.engagementRate !== null ? `互动率 ${detail.engagementRate}%` : undefined,
              },
              {
                label: "硬币 / 弹幕",
                value:
                  detail.coinCount !== null || detail.danmakuCount !== null
                    ? `${formatCompact(detail.coinCount)} / ${formatCompact(detail.danmakuCount)}`
                    : "—",
                sub: "B站创作中心专属",
              },
            ].map((cell) => (
              <div key={cell.label} className="bg-card px-3.5 py-3">
                <div className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                  {cell.label}
                </div>
                <div className="mt-1.5 font-terminal text-base font-semibold tabular-nums text-foreground">
                  {cell.value}
                </div>
                {cell.sub && (
                  <p className="mt-1 truncate font-terminal text-[10px] tabular-nums text-muted-foreground">
                    {cell.sub}
                  </p>
                )}
              </div>
            ))}
          </section>

          {/* Retention Funnel Visualization */}
          <section className="border border-border bg-card">
            <div className="flex items-center gap-2 border-b border-border px-4 py-3">
              <Gauge className="h-4 w-4 text-foreground/70" />
              <div>
                <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
                  观众留存与跳出漏斗（仅基于创作者中心真实采集字段）
                </h2>
                <p className="mt-0.5 text-[11px] text-muted-foreground">
                  对比同平台已同步样本均值，快速定位前 2 秒 / 前 5 秒黄金钩子流失点
                </p>
              </div>
            </div>
            <div className="grid gap-3 p-4 md:grid-cols-2">
              {retentionSteps.map((step) => {
                const pct = step.value !== null ? Math.max(0, Math.min(100, step.value)) : 0
                return (
                  <div key={step.label} className="space-y-2 border border-border bg-black p-3.5">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-xs font-medium text-foreground">{step.label}</span>
                      <span className="font-terminal text-sm font-semibold tabular-nums text-foreground">
                        {step.value !== null ? `${step.value}%` : "待创作者后台采集"}
                      </span>
                    </div>
                    <div className="h-2 w-full bg-card">
                      {step.value !== null && (
                        <div className="h-full bg-foreground/90 transition-all" style={{ width: `${pct}%` }} />
                      )}
                    </div>
                    <div className="flex items-center justify-between font-terminal text-[10px] text-muted-foreground">
                      <span>{step.hint}</span>
                      {step.bench !== null && <span>平台均值 {step.bench}%</span>}
                    </div>
                  </div>
                )
              })}
            </div>
          </section>

          {/* Raw Creator Center Extra Metrics */}
          <section className="border border-border bg-card">
            <div className="border-b border-border px-4 py-3">
              <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
                创作者中心完整扩展字段 (extraMetrics)
              </h2>
            </div>
            <div className="p-4">
              <pre className="overflow-x-auto border border-border bg-black p-3 font-terminal text-[11px] text-foreground/85">
                {JSON.stringify(detail.extraMetrics || {}, null, 2)}
              </pre>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
