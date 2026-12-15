import {
  AccountLeaderboardItem,
  AggregatedChartBucket,
  AnalyticsSummary,
  PlatformBreakdownItem,
  RawChartPoint,
  TimeGranularity,
  VideoAnalytics,
} from "../types"

export interface PlatformMeta {
  value: string
  label: string
  icon: string
}

export const ANALYTICS_PLATFORMS: PlatformMeta[] = [
  { value: "douyin", label: "抖音", icon: "/douYin.svg" },
  { value: "channels", label: "视频号", icon: "/shiPingHao.svg" },
  { value: "bilibili", label: "B站", icon: "/bilibili.svg" },
  { value: "xiaohongshu", label: "小红书", icon: "/xiaoHongShu.svg" },
  { value: "kuaishou", label: "快手", icon: "/kuaiShou.svg" },
  { value: "tiktok", label: "TikTok", icon: "/Tiktok.svg" },
  { value: "youtube", label: "YouTube", icon: "/youtube.svg" },
  { value: "weibo", label: "微博", icon: "/weibo.svg" },
  { value: "wechat_mp", label: "公众号图文", icon: "/wechatMp.svg" },
]

export function isImageTextAnalyticsItem(video: VideoAnalytics): boolean {
  const plat = String(video.platform || "").toLowerCase().trim()
  if (plat === "wechat_mp") return true
  const raw = (video as unknown as { rawData?: unknown }).rawData
  if (raw && typeof raw === "string") {
    const low = raw.toLowerCase()
    return low.includes('"note"') || low.includes('"article"') || low.includes('"image_text"')
  }
  return false
}

export const PLATFORM_META_MAP: Record<string, PlatformMeta> = Object.fromEntries(
  ANALYTICS_PLATFORMS.map((item) => [item.value, item])
)

export function getPlatformMeta(platform: string): PlatformMeta {
  const key = String(platform || "").toLowerCase().trim()
  return (
    PLATFORM_META_MAP[key] || {
      value: key || "unknown",
      label: platform || "未知平台",
      icon: "/Tiktok.svg",
    }
  )
}

export function safeNumber(value: number | null | undefined): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0
}

export function hasNumericMetric(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value)
}

export function formatCompactNumber(num: number | null | undefined): string {
  if (!hasNumericMetric(num)) return "未取得"
  const abs = Math.abs(num)
  if (abs >= 100000000) return `${(num / 100000000).toFixed(2)}亿`
  if (abs >= 10000) return `${(num / 10000).toFixed(1)}w`
  return Math.round(num).toLocaleString()
}

export function formatExactNumber(num: number | null | undefined): string {
  if (!hasNumericMetric(num)) return "未取得"
  return Math.round(num).toLocaleString()
}

export function parsePublishDate(raw: string | null | undefined): Date | null {
  if (!raw) return null
  const text = String(raw).trim()
  if (!text) return null
  // Handle YYYY-MM-DD or YYYY-MM-DDTHH:mm:ss or YYYY-MM-DD HH:mm:ss
  const normalized = text.length === 10 ? `${text}T00:00:00` : text.replace(" ", "T")
  const parsed = new Date(normalized)
  if (Number.isNaN(parsed.getTime())) return null
  return parsed
}

export function formatDateTimeLabel(raw: string | null | undefined): string {
  const date = parsePublishDate(raw)
  if (!date) return raw ? String(raw) : "—"
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, "0")
  const d = String(date.getDate()).padStart(2, "0")
  const hh = String(date.getHours()).padStart(2, "0")
  const mm = String(date.getMinutes()).padStart(2, "0")
  if (String(raw).trim().length === 10) {
    return `${y}-${m}-${d}`
  }
  return `${y}-${m}-${d} ${hh}:${mm}`
}

export function videoInteractions(video: VideoAnalytics): number {
  return (
    safeNumber(video.likeCount) +
    safeNumber(video.commentCount) +
    safeNumber(video.collectCount) +
    safeNumber(video.shareCount)
  )
}

export function videoEngagementRate(video: VideoAnalytics): number | null {
  if (!hasNumericMetric(video.playCount) || video.playCount <= 0) return null
  return (videoInteractions(video) / video.playCount) * 100
}

export interface TimeRangeBounds {
  start?: string
  end?: string
}

export function detectRecommendedGranularity(
  videos: VideoAnalytics[],
  rawChart: RawChartPoint[],
  range?: TimeRangeBounds
): TimeGranularity {
  const rangeStart = range?.start ? parsePublishDate(range.start) : null
  const rangeEnd = range?.end ? parsePublishDate(range.end) : null
  if (rangeStart && rangeEnd && rangeEnd >= rangeStart) {
    const spanDays = (rangeEnd.getTime() - rangeStart.getTime()) / (1000 * 60 * 60 * 24)
    if (spanDays > 200) return "month"
    if (spanDays > 50) return "week"
    return "day"
  }

  const dates: number[] = []
  const source = videos.length > 0 ? videos.map((v) => v.publishDate) : rawChart.map((p) => p.date)
  for (const raw of source) {
    const parsed = parsePublishDate(raw)
    if (parsed) dates.push(parsed.getTime())
  }
  if (dates.length < 2) return "day"
  const min = Math.min(...dates)
  const max = Math.max(...dates)
  const spanDays = (max - min) / (1000 * 60 * 60 * 24)
  if (spanDays > 200) return "month"
  if (spanDays > 50) return "week"
  return "day"
}

function getWeekStart(date: Date): Date {
  const copy = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  const day = copy.getDay()
  const diff = day === 0 ? -6 : 1 - day // Monday start
  copy.setDate(copy.getDate() + diff)
  return copy
}

function makeBucketMeta(parsed: Date, granularity: TimeGranularity) {
  const y = parsed.getFullYear()
  const m = String(parsed.getMonth() + 1).padStart(2, "0")
  const d = String(parsed.getDate()).padStart(2, "0")

  if (granularity === "month") {
    return {
      key: `${y}-${m}`,
      sortKey: `${y}-${m}-01`,
      fullLabel: `${y}年${Number(m)}月`,
      year: y,
    }
  }
  if (granularity === "week") {
    const ws = getWeekStart(parsed)
    const wy = ws.getFullYear()
    const wm = String(ws.getMonth() + 1).padStart(2, "0")
    const wd = String(ws.getDate()).padStart(2, "0")
    const we = new Date(ws)
    we.setDate(ws.getDate() + 6)
    const em = String(we.getMonth() + 1).padStart(2, "0")
    const ed = String(we.getDate()).padStart(2, "0")
    return {
      key: `${wy}-W-${wm}-${wd}`,
      sortKey: `${wy}-${wm}-${wd}`,
      fullLabel: `${wy}/${wm}/${wd} – ${em}/${ed}`,
      year: wy,
    }
  }
  return {
    key: `${y}-${m}-${d}`,
    sortKey: `${y}-${m}-${d}`,
    fullLabel: `${y}年${Number(m)}月${Number(d)}日`,
    year: y,
  }
}

export function buildTimeSeries(
  videos: VideoAnalytics[],
  rawChart: RawChartPoint[],
  granularity: TimeGranularity,
  range?: TimeRangeBounds
): AggregatedChartBucket[] {
  type BucketAcc = AggregatedChartBucket & { sortKey: string; year: number }
  const map = new Map<string, BucketAcc>()
  const years = new Set<number>()
  let minParsed: Date | null = null
  let maxParsed: Date | null = null

  const ensureBucket = (parsed: Date): BucketAcc => {
    const meta = makeBucketMeta(parsed, granularity)
    years.add(meta.year)
    const existing = map.get(meta.key)
    if (existing) return existing
    const created: BucketAcc = {
      bucketKey: meta.key,
      sortKey: meta.sortKey,
      year: meta.year,
      label: "",
      fullLabel: meta.fullLabel,
      playCount: 0,
      likeCount: 0,
      commentCount: 0,
      collectCount: 0,
      shareCount: 0,
      interactions: 0,
      videoCount: 0,
      playsCoveredCount: 0,
    }
    map.set(meta.key, created)
    return created
  }

  const items =
    videos.length > 0
      ? videos.map((v) => ({
          date: v.publishDate,
          playCount: v.playCount,
          likeCount: v.likeCount,
          commentCount: v.commentCount,
          collectCount: v.collectCount,
          shareCount: v.shareCount ?? 0,
          videoCount: 1,
        }))
      : rawChart.map((p) => ({
          date: p.date,
          playCount: p.playCount,
          likeCount: p.likeCount,
          commentCount: p.commentCount,
          collectCount: p.collectCount,
          shareCount: 0,
          videoCount: 1,
        }))

  for (const item of items) {
    const parsed = parsePublishDate(item.date)
    if (!parsed) continue
    if (!minParsed || parsed < minParsed) minParsed = parsed
    if (!maxParsed || parsed > maxParsed) maxParsed = parsed

    const existing = ensureBucket(parsed)

    if (hasNumericMetric(item.playCount)) {
      existing.playCount += item.playCount
      existing.playsCoveredCount += item.videoCount
    }
    const likes = safeNumber(item.likeCount)
    const comments = safeNumber(item.commentCount)
    const collects = safeNumber(item.collectCount)
    const shares = safeNumber(item.shareCount)

    existing.likeCount += likes
    existing.commentCount += comments
    existing.collectCount += collects
    existing.shareCount += shares
    existing.interactions += likes + comments + collects + shares
    existing.videoCount += item.videoCount
  }

  // Fill continuous empty buckets across the selected date range (or min..max span)
  if (map.size > 0) {
    const rangeStart = range?.start ? parsePublishDate(range.start) : null
    const rangeEnd = range?.end ? parsePublishDate(range.end) : null
    const boundStart = rangeStart ?? minParsed
    const boundEnd = rangeEnd ?? maxParsed
    if (boundStart && boundEnd && boundStart <= boundEnd) {
      if (granularity === "month") {
        let cur = new Date(boundStart.getFullYear(), boundStart.getMonth(), 1)
        const endMonth = new Date(boundEnd.getFullYear(), boundEnd.getMonth(), 1)
        for (let guard = 0; cur <= endMonth && guard < 120; guard++) {
          ensureBucket(cur)
          cur = new Date(cur.getFullYear(), cur.getMonth() + 1, 1)
        }
      } else if (granularity === "week") {
        let cur = getWeekStart(boundStart)
        const endWeek = getWeekStart(boundEnd)
        for (let guard = 0; cur <= endWeek && guard < 260; guard++) {
          ensureBucket(cur)
          cur = new Date(cur.getFullYear(), cur.getMonth(), cur.getDate() + 7)
        }
      } else {
        const spanDays = Math.round((boundEnd.getTime() - boundStart.getTime()) / (1000 * 60 * 60 * 24))
        if (spanDays <= 400) {
          let cur = new Date(boundStart.getFullYear(), boundStart.getMonth(), boundStart.getDate())
          const endDay = new Date(boundEnd.getFullYear(), boundEnd.getMonth(), boundEnd.getDate())
          for (let guard = 0; cur <= endDay && guard <= 400; guard++) {
            ensureBucket(cur)
            cur = new Date(cur.getFullYear(), cur.getMonth(), cur.getDate() + 1)
          }
        }
      }
    }
  }

  const multiYear = years.size > 1
  const sorted = Array.from(map.values()).sort((a, b) => a.sortKey.localeCompare(b.sortKey))

  return sorted.map((bucket) => {
    const [, mm, dd] = bucket.sortKey.split("-")
    const yy = String(bucket.year).slice(-2)
    let label = ""
    if (granularity === "month") {
      label = multiYear ? `${yy}/${mm}` : `${Number(mm)}月`
    } else {
      label = multiYear ? `${yy}/${Number(mm)}/${Number(dd)}` : `${Number(mm)}/${Number(dd)}`
    }
    return {
      bucketKey: bucket.bucketKey,
      label,
      fullLabel: bucket.fullLabel,
      playCount: bucket.playCount,
      likeCount: bucket.likeCount,
      commentCount: bucket.commentCount,
      collectCount: bucket.collectCount,
      shareCount: bucket.shareCount,
      interactions: bucket.interactions,
      videoCount: bucket.videoCount,
      playsCoveredCount: bucket.playsCoveredCount,
    }
  })
}

export interface ComputedKpis {
  totalVideos: number
  loadedVideos: number
  totalPlays: number
  totalLikes: number
  totalComments: number
  totalCollects: number
  totalShares: number
  totalInteractions: number
  playsCoveredVideos: number
  avgPlaysCovered: number | null
  avgInteractions: number
  engagementRate: number | null
  activePlatformCount: number
  activeAccountCount: number
  latestUpdatedAt: string | null
}

export function computeKpiMetrics(summary: AnalyticsSummary, videos: VideoAnalytics[]): ComputedKpis {
  const loadedVideos = videos.length
  const totalShares = videos.reduce((acc, v) => acc + safeNumber(v.shareCount), 0)

  let playsCoveredVideos = 0
  let coveredPlaysSum = 0
  let coveredInteractionsSum = 0
  const platforms = new Set<string>()
  const accounts = new Set<string>()
  let latestUpdatedAt: string | null = null

  for (const video of videos) {
    if (video.platform) platforms.add(video.platform)
    if (video.accountId) accounts.add(String(video.accountId))
    if (hasNumericMetric(video.playCount)) {
      playsCoveredVideos += 1
      coveredPlaysSum += video.playCount
      if (video.playCount > 0) {
        coveredInteractionsSum += videoInteractions(video)
      }
    }
    if (video.lastUpdated) {
      if (!latestUpdatedAt || video.lastUpdated > latestUpdatedAt) {
        latestUpdatedAt = video.lastUpdated
      }
    }
  }

  const totalVideos = summary.totalVideos || loadedVideos
  const totalPlays = summary.totalPlays
  const totalLikes = summary.totalLikes
  const totalComments = summary.totalComments
  const totalCollects = summary.totalCollects
  const totalInteractions = totalLikes + totalComments + totalCollects + totalShares

  const avgPlaysCovered =
    playsCoveredVideos > 0
      ? coveredPlaysSum / playsCoveredVideos
      : summary.avgPlayCount > 0
        ? summary.avgPlayCount
        : null

  const avgInteractions = totalVideos > 0 ? totalInteractions / totalVideos : 0
  const engagementRate = coveredPlaysSum > 0 ? (coveredInteractionsSum / coveredPlaysSum) * 100 : null

  return {
    totalVideos,
    loadedVideos,
    totalPlays,
    totalLikes,
    totalComments,
    totalCollects,
    totalShares,
    totalInteractions,
    playsCoveredVideos,
    avgPlaysCovered,
    avgInteractions,
    engagementRate,
    activePlatformCount: platforms.size,
    activeAccountCount: accounts.size,
    latestUpdatedAt,
  }
}

export function buildPlatformBreakdown(videos: VideoAnalytics[]): PlatformBreakdownItem[] {
  const map = new Map<
    string,
    {
      videoCount: number
      totalPlays: number
      playsCoveredCount: number
      totalLikes: number
      totalComments: number
      totalCollects: number
      totalShares: number
    }
  >()

  for (const video of videos) {
    const key = String(video.platform || "unknown").toLowerCase()
    const current = map.get(key) || {
      videoCount: 0,
      totalPlays: 0,
      playsCoveredCount: 0,
      totalLikes: 0,
      totalComments: 0,
      totalCollects: 0,
      totalShares: 0,
    }
    current.videoCount += 1
    if (hasNumericMetric(video.playCount)) {
      current.totalPlays += video.playCount
      current.playsCoveredCount += 1
    }
    current.totalLikes += safeNumber(video.likeCount)
    current.totalComments += safeNumber(video.commentCount)
    current.totalCollects += safeNumber(video.collectCount)
    current.totalShares += safeNumber(video.shareCount)
    map.set(key, current)
  }

  const totalVideos = videos.length || 1
  return Array.from(map.entries())
    .map(([platform, stats]) => {
      const meta = getPlatformMeta(platform)
      const totalInteractions =
        stats.totalLikes + stats.totalComments + stats.totalCollects + stats.totalShares
      return {
        platform,
        label: meta.label,
        icon: meta.icon,
        videoCount: stats.videoCount,
        videoShare: (stats.videoCount / totalVideos) * 100,
        totalPlays: stats.totalPlays,
        playsCoveredCount: stats.playsCoveredCount,
        totalLikes: stats.totalLikes,
        totalComments: stats.totalComments,
        totalCollects: stats.totalCollects,
        totalShares: stats.totalShares,
        totalInteractions,
        avgInteractions: stats.videoCount > 0 ? totalInteractions / stats.videoCount : 0,
        avgPlays: stats.playsCoveredCount > 0 ? stats.totalPlays / stats.playsCoveredCount : null,
      }
    })
    .sort((a, b) => b.totalInteractions - a.totalInteractions || b.videoCount - a.videoCount)
}

export function buildAccountLeaderboard(
  videos: VideoAnalytics[],
  accountLookup?: Map<string, { name: string; avatar?: string | null; platform?: string }>
): AccountLeaderboardItem[] {
  const map = new Map<string, AccountLeaderboardItem>()

  for (const video of videos) {
    const accountId = String(video.accountId || `${video.platform}_unassigned`)
    const meta = getPlatformMeta(video.platform)
    const fallback = accountLookup?.get(accountId)
    const accountName =
      (video.accountName && video.accountName.trim()) ||
      (fallback?.name && fallback.name.trim()) ||
      accountId

    const current = map.get(accountId) || {
      accountId,
      accountName,
      accountAvatar: video.accountAvatar || fallback?.avatar || null,
      platform: video.platform,
      platformLabel: meta.label,
      platformIcon: meta.icon,
      videoCount: 0,
      totalPlays: 0,
      playsCoveredCount: 0,
      totalLikes: 0,
      totalComments: 0,
      totalCollects: 0,
      totalShares: 0,
      totalInteractions: 0,
      avgInteractions: 0,
    }

    current.videoCount += 1
    if (hasNumericMetric(video.playCount)) {
      current.totalPlays += video.playCount
      current.playsCoveredCount += 1
    }
    const likes = safeNumber(video.likeCount)
    const comments = safeNumber(video.commentCount)
    const collects = safeNumber(video.collectCount)
    const shares = safeNumber(video.shareCount)
    current.totalLikes += likes
    current.totalComments += comments
    current.totalCollects += collects
    current.totalShares += shares
    current.totalInteractions += likes + comments + collects + shares
    current.avgInteractions = current.totalInteractions / current.videoCount

    map.set(accountId, current)
  }

  return Array.from(map.values()).sort(
    (a, b) => b.totalInteractions - a.totalInteractions || b.totalPlays - a.totalPlays
  )
}

export function getTopVideos(
  videos: VideoAnalytics[],
  sortBy: "play" | "like" | "interaction" | "collect",
  limit = 5
): VideoAnalytics[] {
  return [...videos]
    .sort((a, b) => {
      if (sortBy === "play") {
        const av = hasNumericMetric(a.playCount) ? a.playCount : -1
        const bv = hasNumericMetric(b.playCount) ? b.playCount : -1
        return bv - av || videoInteractions(b) - videoInteractions(a)
      }
      if (sortBy === "like") {
        return safeNumber(b.likeCount) - safeNumber(a.likeCount)
      }
      if (sortBy === "collect") {
        return safeNumber(b.collectCount) - safeNumber(a.collectCount)
      }
      return videoInteractions(b) - videoInteractions(a)
    })
    .slice(0, limit)
}
