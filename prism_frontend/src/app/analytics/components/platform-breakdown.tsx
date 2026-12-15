"use client"

import { useState } from "react"
import Image from "next/image"
import Link from "next/link"
import { ArrowUpRight, Award, Layers, Users, Video as VideoIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"
import { AccountLeaderboardItem, PlatformBreakdownItem, VideoAnalytics } from "../types"
import {
  formatCompactNumber,
  getPlatformMeta,
  hasNumericMetric,
  safeNumber,
  videoInteractions,
} from "../lib/analytics-metrics"

interface PlatformBreakdownProps {
  platforms: PlatformBreakdownItem[]
  accounts: AccountLeaderboardItem[]
  videos: VideoAnalytics[]
  activePlatformFilter: string | null
  activeAccountFilter: string | null
  onTogglePlatformFilter: (platform: string) => void
  onToggleAccountFilter: (accountId: string) => void
  onSelectVideo: (video: VideoAnalytics) => void
}

type RightTab = "top_videos" | "accounts"
type TopSort = "interaction" | "play" | "like" | "collect"

export function PlatformBreakdown({
  platforms,
  accounts,
  videos,
  activePlatformFilter,
  activeAccountFilter,
  onTogglePlatformFilter,
  onToggleAccountFilter,
  onSelectVideo,
}: PlatformBreakdownProps) {
  const [rightTab, setRightTab] = useState<RightTab>("top_videos")
  const [topSort, setTopSort] = useState<TopSort>("interaction")

  const maxInteractions = Math.max(1, ...platforms.map((p) => p.totalInteractions))
  const maxAccountInteractions = Math.max(1, ...accounts.map((a) => a.totalInteractions))

  const topVideos = [...videos]
    .sort((a, b) => {
      if (topSort === "play") {
        const av = hasNumericMetric(a.playCount) ? a.playCount : -1
        const bv = hasNumericMetric(b.playCount) ? b.playCount : -1
        return bv - av || videoInteractions(b) - videoInteractions(a)
      }
      if (topSort === "like") return safeNumber(b.likeCount) - safeNumber(a.likeCount)
      if (topSort === "collect") return safeNumber(b.collectCount) - safeNumber(a.collectCount)
      return videoInteractions(b) - videoInteractions(a)
    })
    .slice(0, 5)

  const metricLabelOf = (video: VideoAnalytics): string => {
    if (topSort === "play") return hasNumericMetric(video.playCount) ? formatCompactNumber(video.playCount) : "未取得"
    if (topSort === "like") return formatCompactNumber(video.likeCount)
    if (topSort === "collect") return formatCompactNumber(video.collectCount)
    return formatCompactNumber(videoInteractions(video))
  }

  return (
    <div className="grid gap-3 lg:grid-cols-12">
      {/* Left: Platform Matrix */}
      <section className="flex flex-col border border-border bg-card lg:col-span-6">
        <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-foreground/70" />
            <div>
              <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
                平台矩阵对比
              </h2>
              <p className="text-[11px] text-muted-foreground">
                按平台汇总作品数、播放覆盖与互动贡献，点击行可快速下钻筛选
              </p>
            </div>
          </div>
          <span className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
            {platforms.length} 活跃平台
          </span>
        </div>

        <div className="flex-1 divide-y divide-border/70">
          {platforms.length === 0 ? (
            <div className="flex h-48 items-center justify-center text-xs text-muted-foreground">
              当前筛选条件下暂无平台数据
            </div>
          ) : (
            platforms.map((item) => {
              const barPct = Math.max(4, Math.round((item.totalInteractions / maxInteractions) * 100))
              const isSelected = activePlatformFilter === item.platform
              return (
                <div
                  key={item.platform}
                  onClick={() => onTogglePlatformFilter(item.platform)}
                  className={cn(
                    "group cursor-pointer px-4 py-3 transition-colors hover:bg-accent/45",
                    isSelected && "bg-accent/65"
                  )}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center border border-border bg-black">
                        <Image
                          src={item.icon}
                          alt={item.label}
                          width={15}
                          height={15}
                          className="object-contain"
                        />
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-medium text-foreground">{item.label}</span>
                          <Badge
                            variant="outline"
                            className="border-border bg-black px-1.5 py-0 font-terminal text-[10px] font-normal text-muted-foreground"
                          >
                            {item.videoCount} 条 · {item.videoShare.toFixed(0)}%
                          </Badge>
                          {isSelected && (
                            <span className="bg-primary px-1.5 py-0.5 font-terminal text-[9px] font-semibold uppercase text-primary-foreground">
                              已筛选
                            </span>
                          )}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 font-terminal text-[11px] tabular-nums text-muted-foreground">
                          <span>
                            播放{" "}
                            <strong className="font-medium text-foreground/90">
                              {item.playsCoveredCount > 0 ? formatCompactNumber(item.totalPlays) : "未取得"}
                            </strong>
                          </span>
                          <span>
                            点赞 <strong className="font-medium text-foreground/90">{formatCompactNumber(item.totalLikes)}</strong>
                          </span>
                          <span>
                            评论 <strong className="font-medium text-foreground/90">{formatCompactNumber(item.totalComments)}</strong>
                          </span>
                          <span>
                            收藏 <strong className="font-medium text-foreground/90">{formatCompactNumber(item.totalCollects)}</strong>
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-3 text-right">
                      <div>
                        <div className="font-terminal text-sm font-semibold tabular-nums text-foreground">
                          {formatCompactNumber(item.totalInteractions)}
                        </div>
                        <div className="font-terminal text-[10px] tabular-nums text-muted-foreground">
                          条均 {formatCompactNumber(Math.round(item.avgInteractions))} 互动
                        </div>
                      </div>
                      <Link
                        href={`/analytics/videos/${encodeURIComponent(item.platform)}`}
                        onClick={(e) => e.stopPropagation()}
                        title={`前往${item.label}采集明细`}
                        className="flex h-7 w-7 items-center justify-center border border-border bg-black text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                      >
                        <ArrowUpRight className="h-3.5 w-3.5" />
                      </Link>
                    </div>
                  </div>

                  {/* Proportional monochrome bar */}
                  <div className="mt-2.5 h-1.5 w-full bg-black">
                    <div
                      className="h-full bg-foreground/85 transition-all duration-300"
                      style={{ width: `${barPct}%` }}
                    />
                  </div>
                </div>
              )
            })
          )}
        </div>
      </section>

      {/* Right: Top Videos & Account Leaderboard */}
      <section className="flex flex-col border border-border bg-card lg:col-span-6">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-1 border border-border bg-black p-0.5">
            <button
              type="button"
              onClick={() => setRightTab("top_videos")}
              className={cn(
                "flex items-center gap-1.5 px-2.5 py-1 font-terminal text-[11px] font-medium transition-colors",
                rightTab === "top_videos"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              <Award className="h-3.5 w-3.5" />
              爆款内容 Top 5
            </button>
            <button
              type="button"
              onClick={() => setRightTab("accounts")}
              className={cn(
                "flex items-center gap-1.5 px-2.5 py-1 font-terminal text-[11px] font-medium transition-colors",
                rightTab === "accounts"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              <Users className="h-3.5 w-3.5" />
              账号贡献 ({accounts.length})
            </button>
          </div>

          {rightTab === "top_videos" && (
            <div className="flex items-center gap-0.5 border border-border bg-black p-0.5">
              {(
                [
                  { key: "interaction", label: "总互动" },
                  { key: "play", label: "播放" },
                  { key: "like", label: "点赞" },
                  { key: "collect", label: "收藏" },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setTopSort(opt.key)}
                  className={cn(
                    "px-2 py-0.5 text-[10px] font-medium transition-colors",
                    topSort === opt.key
                      ? "bg-accent text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="flex-1 divide-y divide-border/70">
          {rightTab === "top_videos" ? (
            topVideos.length === 0 ? (
              <div className="flex h-48 items-center justify-center text-xs text-muted-foreground">
                暂无作品排行数据
              </div>
            ) : (
              topVideos.map((video, idx) => {
                const meta = getPlatformMeta(video.platform)
                const cleanTitle = (video.title || "").replace(/\s+/g, " ").trim() || video.videoId
                return (
                  <button
                    key={`${video.id}-${video.videoId}`}
                    type="button"
                    onClick={() => onSelectVideo(video)}
                    className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition-colors hover:bg-accent/45"
                  >
                    <span className="w-5 shrink-0 font-terminal text-xs font-semibold tabular-nums text-muted-foreground">
                      {String(idx + 1).padStart(2, "0")}
                    </span>

                    <div className="relative h-9 w-14 shrink-0 overflow-hidden border border-border bg-black">
                      {video.thumbnail ? (
                        <img
                          src={video.thumbnail}
                          alt={cleanTitle}
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center">
                          <VideoIcon className="h-3.5 w-3.5 text-muted-foreground/50" />
                        </div>
                      )}
                    </div>

                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-medium text-foreground/95" title={video.title}>
                        {cleanTitle}
                      </p>
                      <div className="mt-0.5 flex items-center gap-2 text-[10px] text-muted-foreground">
                        <span className="inline-flex items-center gap-1">
                          <Image src={meta.icon} alt={meta.label} width={11} height={11} className="object-contain" />
                          {meta.label}
                        </span>
                        {video.accountName && <span className="truncate">· {video.accountName}</span>}
                      </div>
                    </div>

                    <div className="shrink-0 text-right">
                      <div className="font-terminal text-xs font-semibold tabular-nums text-foreground">
                        {metricLabelOf(video)}
                      </div>
                      <div className="font-terminal text-[10px] tabular-nums text-muted-foreground">
                        赞 {formatCompactNumber(video.likeCount)} · 藏 {formatCompactNumber(video.collectCount)}
                      </div>
                    </div>
                  </button>
                )
              })
            )
          ) : accounts.length === 0 ? (
            <div className="flex h-48 items-center justify-center text-xs text-muted-foreground">
              暂无账号排行数据
            </div>
          ) : (
            accounts.slice(0, 6).map((account, idx) => {
              const barPct = Math.max(4, Math.round((account.totalInteractions / maxAccountInteractions) * 100))
              const isSelected = activeAccountFilter === account.accountId
              return (
                <div
                  key={account.accountId}
                  onClick={() => onToggleAccountFilter(account.accountId)}
                  className={cn(
                    "cursor-pointer px-4 py-2.5 transition-colors hover:bg-accent/45",
                    isSelected && "bg-accent/65"
                  )}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="w-5 shrink-0 font-terminal text-xs font-semibold tabular-nums text-muted-foreground">
                        {String(idx + 1).padStart(2, "0")}
                      </span>
                      <div className="relative h-8 w-8 shrink-0 border border-border bg-black">
                        {account.accountAvatar ? (
                          <img
                            src={account.accountAvatar}
                            alt={account.accountName}
                            referrerPolicy="no-referrer"
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <div className="flex h-full w-full items-center justify-center text-xs font-medium text-foreground/70">
                            {account.accountName.slice(0, 1)}
                          </div>
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-xs font-medium text-foreground">{account.accountName}</span>
                          <Badge
                            variant="outline"
                            className="border-border bg-black px-1 py-0 font-terminal text-[9px] text-muted-foreground"
                          >
                            {account.platformLabel}
                          </Badge>
                        </div>
                        <p className="mt-0.5 font-terminal text-[10px] tabular-nums text-muted-foreground">
                          {account.videoCount} 条作品 · 播放{" "}
                          {account.playsCoveredCount > 0 ? formatCompactNumber(account.totalPlays) : "未取得"}
                        </p>
                      </div>
                    </div>

                    <div className="shrink-0 text-right">
                      <div className="font-terminal text-xs font-semibold tabular-nums text-foreground">
                        {formatCompactNumber(account.totalInteractions)}
                      </div>
                      <div className="font-terminal text-[10px] tabular-nums text-muted-foreground">
                        条均 {formatCompactNumber(Math.round(account.avgInteractions))}
                      </div>
                    </div>
                  </div>
                  <div className="mt-2 h-1 w-full bg-black">
                    <div className="h-full bg-foreground/80" style={{ width: `${barPct}%` }} />
                  </div>
                </div>
              )
            })
          )}
        </div>
      </section>
    </div>
  )
}
