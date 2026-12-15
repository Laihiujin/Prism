"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import {
  Activity,
  ArrowUpRight,
  BarChart2,
  BarChart3,
  Bookmark,
  Check,
  ChevronDown,
  Download,
  Filter as FilterIcon,
  Heart,
  Info,
  Landmark,
  LineChart as LineChartIcon,
  Loader2,
  Newspaper,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Video as VideoIcon,
  X,
} from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { DatePicker } from "@/components/ui/date-picker"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { useToast } from "@/components/ui/use-toast"
import { cn } from "@/lib/utils"

import { AnalyticsChart } from "./components/analytics-chart"
import { PlatformBreakdown } from "./components/platform-breakdown"
import { StatsCard } from "./components/stats-card"
import { VideoDataTable } from "./components/video-data-table"
import {
  ANALYTICS_PLATFORMS,
  buildAccountLeaderboard,
  buildPlatformBreakdown,
  buildTimeSeries,
  computeKpiMetrics,
  detectRecommendedGranularity,
  formatCompactNumber,
  formatExactNumber,
  getPlatformMeta,
  isImageTextAnalyticsItem,
} from "./lib/analytics-metrics"
import {
  AnalyticsSummary,
  ChartMetricKey,
  ChartVisualMode,
  RawChartPoint,
  TimeGranularity,
  VideoAnalytics,
} from "./types"

const TIME_PRESETS = [
  { value: "7d", label: "近7天" },
  { value: "30d", label: "近30天" },
  { value: "90d", label: "近90天" },
  { value: "365d", label: "近1年" },
  { value: "all", label: "全部" },
  { value: "custom", label: "自定义" },
] as const

const METRIC_CONFIG: Record<
  ChartMetricKey,
  { label: string; dataKey: "playCount" | "likeCount" | "commentCount" | "collectCount" | "videoCount"; unit: string }
> = {
  play: { label: "播放量", dataKey: "playCount", unit: "" },
  like: { label: "点赞", dataKey: "likeCount", unit: "" },
  comment: { label: "评论", dataKey: "commentCount", unit: "" },
  collect: { label: "收藏", dataKey: "collectCount", unit: "" },
  videos: { label: "发文量", dataKey: "videoCount", unit: "条" },
}

const GRANULARITY_OPTIONS: Array<{ value: TimeGranularity; label: string }> = [
  { value: "day", label: "按日" },
  { value: "week", label: "按周" },
  { value: "month", label: "按月" },
]

interface RawAccount {
  id?: string | number
  account_id?: string
  user_id?: string
  name?: string
  original_name?: string
  platform?: string
  avatar?: string
}

export default function AnalyticsPage() {
  const { toast } = useToast()

  // Time range state
  const [timePreset, setTimePreset] = useState<string>("all")
  const [startDate, setStartDate] = useState<string>()
  const [endDate, setEndDate] = useState<string>()

  // Platform & account selection state
  const [selectedPlatforms, setSelectedPlatforms] = useState<string[]>([])
  const [selectedAccounts, setSelectedAccounts] = useState<string[]>([])
  const [contentTypeFilter, setContentTypeFilter] = useState<"all" | "video" | "image_text">("all")

  // Account drawer state
  const [accountDrawerOpen, setAccountDrawerOpen] = useState(false)
  const [accountSearchKeyword, setAccountSearchKeyword] = useState("")
  const [accountDrawerPage, setAccountDrawerPage] = useState(1)
  const accountDrawerPerPage = 20

  // Chart controls
  const [chartMetric, setChartMetric] = useState<ChartMetricKey>("play")
  const [chartVisualMode, setChartVisualMode] = useState<ChartVisualMode>("area")
  const [granularityOverride, setGranularityOverride] = useState<TimeGranularity | null>(null)

  // Selected video for detail sheet
  const [selectedVideo, setSelectedVideo] = useState<VideoAnalytics | null>(null)
  const [feishuSyncing, setFeishuSyncing] = useState<"bitable" | "sheet" | null>(null)
  const [feishuUrl, setFeishuUrl] = useState<string | null>(null)

  // Fetch accounts
  const {
    data: accountsData,
    isFetching: accountsFetching,
    refetch: refetchAccounts,
  } = useQuery({
    queryKey: ["accounts"],
    queryFn: async () => {
      const res = await fetch("/api/accounts?all=true", { cache: "no-store" })
      if (!res.ok) throw new Error("Failed to fetch accounts")
      return res.json()
    },
    refetchInterval: 30000,
  })

  const accounts: RawAccount[] = useMemo(() => {
    if (Array.isArray(accountsData)) return accountsData
    if (Array.isArray((accountsData as { data?: RawAccount[] } | undefined)?.data)) {
      return (accountsData as { data: RawAccount[] }).data
    }
    return []
  }, [accountsData])

  const accountIdOf = useCallback((account: RawAccount) => {
    return String(account?.id ?? account?.account_id ?? "").trim()
  }, [])

  const getAccountDisplayName = useCallback((account: RawAccount) => {
    return (
      (account.original_name && account.original_name.trim()) ||
      (account.name && !account.name.startsWith("account_") ? account.name : null) ||
      account.user_id ||
      account.account_id ||
      String(account.id ?? "未命名账号")
    )
  }, [])

  const accountLookup = useMemo(() => {
    const map = new Map<string, { name: string; avatar?: string | null; platform?: string }>()
    for (const acc of accounts) {
      const id = accountIdOf(acc)
      if (!id) continue
      map.set(id, {
        name: getAccountDisplayName(acc),
        avatar: acc.avatar || null,
        platform: acc.platform,
      })
    }
    return map
  }, [accounts, accountIdOf, getAccountDisplayName])

  // Platforms that actually have accounts in this workspace
  const availablePlatformCounts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const acc of accounts) {
      if (!acc.platform) continue
      counts.set(acc.platform, (counts.get(acc.platform) || 0) + 1)
    }
    return counts
  }, [accounts])

  const initializedRef = useRef(false)
  useEffect(() => {
    if (accounts.length === 0 || initializedRef.current) return
    const allPlatformValues = ANALYTICS_PLATFORMS.map((p) => p.value)
    const defaultAccountIds = accounts
      .filter((acc) => acc.platform && allPlatformValues.includes(acc.platform))
      .map(accountIdOf)
      .filter(Boolean)

    setSelectedPlatforms(allPlatformValues)
    setSelectedAccounts(defaultAccountIds)
    initializedRef.current = true
  }, [accounts, accountIdOf])

  const filteredAccounts = useMemo(() => {
    if (selectedPlatforms.length === 0) return []
    return accounts.filter((acc) => acc.platform && selectedPlatforms.includes(acc.platform))
  }, [accounts, selectedPlatforms])

  const validAccountIdSet = useMemo(
    () => new Set(filteredAccounts.map(accountIdOf).filter(Boolean)),
    [filteredAccounts, accountIdOf]
  )

  // Only pass explicit accounts filter when user narrowed accounts within selected platforms;
  // otherwise wechat_mp image-text articles (which don't require login accounts) are preserved.
  const hasExplicitAccountFilter = useMemo(() => {
    if (filteredAccounts.length === 0) return false
    return selectedAccounts.length < filteredAccounts.length
  }, [filteredAccounts.length, selectedAccounts.length])

  useEffect(() => {
    if (selectedAccounts.length === 0) return
    const cleaned = selectedAccounts.filter((id) => validAccountIdSet.has(id))
    if (cleaned.length !== selectedAccounts.length) {
      setSelectedAccounts(cleaned)
    }
  }, [validAccountIdSet, selectedAccounts])

  // Date range calculation (inclusive N days in local calendar)
  const dateRange = useMemo(() => {
    if (timePreset === "custom") return { start: startDate, end: endDate }
    if (timePreset === "all") return { start: undefined, end: undefined }

    const formatLocalDate = (d: Date) => {
      const y = d.getFullYear()
      const m = String(d.getMonth() + 1).padStart(2, "0")
      const day = String(d.getDate()).padStart(2, "0")
      return `${y}-${m}-${day}`
    }

    const today = new Date()
    const end = formatLocalDate(today)
    const start = new Date(today.getFullYear(), today.getMonth(), today.getDate())
    const dayMap: Record<string, number> = {
      "7d": 7,
      "30d": 30,
      "90d": 90,
      "365d": 365,
    }
    const offset = dayMap[timePreset]
    if (offset) start.setDate(start.getDate() - (offset - 1))
    return { start: formatLocalDate(start), end }
  }, [timePreset, startDate, endDate])

  // Fetch analytics data
  const {
    data: analyticsData,
    isLoading,
    isFetching: analyticsFetching,
    refetch: refetchAnalytics,
  } = useQuery({
    queryKey: [
      "analytics",
      dateRange.start,
      dateRange.end,
      selectedPlatforms,
      selectedAccounts,
      hasExplicitAccountFilter,
    ],
    queryFn: async () => {
      if (selectedPlatforms.length === 0 || (filteredAccounts.length > 0 && selectedAccounts.length === 0 && !selectedPlatforms.includes("wechat_mp"))) {
        return {
          code: 200,
          summary: {
            totalVideos: 0,
            totalPlays: 0,
            totalLikes: 0,
            totalComments: 0,
            totalCollects: 0,
            avgPlayCount: 0,
          },
          videos: [],
          chartData: [],
        }
      }

      const params = new URLSearchParams()
      params.set("limit", "5000")
      if (dateRange.start) params.append("startDate", dateRange.start)
      if (dateRange.end) params.append("endDate", dateRange.end)

      if (selectedPlatforms.length > 0 && selectedPlatforms.length < ANALYTICS_PLATFORMS.length) {
        selectedPlatforms.forEach((p) => params.append("platforms", p))
      }
      if (hasExplicitAccountFilter && selectedAccounts.length > 0) {
        selectedAccounts.forEach((a) => params.append("accounts", a))
      }

      const res = await fetch(`/api/analytics?${params.toString()}`, { cache: "no-store" })
      if (!res.ok) throw new Error("Failed to fetch analytics")
      return res.json()
    },
  })

  const rawSummary: AnalyticsSummary = useMemo(
    () =>
      analyticsData?.summary || {
        totalVideos: 0,
        totalPlays: 0,
        totalLikes: 0,
        totalComments: 0,
        totalCollects: 0,
        avgPlayCount: 0,
      },
    [analyticsData]
  )

  const allVideos: VideoAnalytics[] = useMemo(() => analyticsData?.videos || [], [analyticsData])
  const videos: VideoAnalytics[] = useMemo(() => {
    if (contentTypeFilter === "all") return allVideos
    if (contentTypeFilter === "image_text") {
      return allVideos.filter((v) => isImageTextAnalyticsItem(v))
    }
    return allVideos.filter((v) => !isImageTextAnalyticsItem(v))
  }, [allVideos, contentTypeFilter])

  const summary: AnalyticsSummary = useMemo(() => {
    if (contentTypeFilter === "all") return rawSummary
    const totalVideos = videos.length
    const totalPlays = videos.reduce((acc, v) => acc + (typeof v.playCount === "number" ? v.playCount : 0), 0)
    const totalLikes = videos.reduce((acc, v) => acc + (typeof v.likeCount === "number" ? v.likeCount : 0), 0)
    const totalComments = videos.reduce((acc, v) => acc + (typeof v.commentCount === "number" ? v.commentCount : 0), 0)
    const totalCollects = videos.reduce((acc, v) => acc + (typeof v.collectCount === "number" ? v.collectCount : 0), 0)
    return {
      totalVideos,
      totalPlays,
      totalLikes,
      totalComments,
      totalCollects,
      avgPlayCount: totalVideos > 0 ? totalPlays / totalVideos : 0,
    }
  }, [contentTypeFilter, rawSummary, videos])

  const rawChartData: RawChartPoint[] = useMemo(
    () => (contentTypeFilter === "all" ? analyticsData?.chartData || [] : []),
    [analyticsData, contentTypeFilter]
  )

  // Computed SaaS metrics
  const kpis = useMemo(() => computeKpiMetrics(summary, videos), [summary, videos])
  const platformBreakdown = useMemo(() => buildPlatformBreakdown(videos), [videos])
  const accountLeaderboard = useMemo(
    () => buildAccountLeaderboard(videos, accountLookup),
    [videos, accountLookup]
  )

  const recommendedGranularity = useMemo(
    () => detectRecommendedGranularity(videos, rawChartData, dateRange),
    [videos, rawChartData, dateRange]
  )
  const activeGranularity: TimeGranularity = granularityOverride ?? recommendedGranularity

  const chartBuckets = useMemo(
    () => buildTimeSeries(videos, rawChartData, activeGranularity, dateRange),
    [videos, rawChartData, activeGranularity, dateRange]
  )

  // Chart summary stats for active metric
  const chartStats = useMemo(() => {
    const key = METRIC_CONFIG[chartMetric].dataKey
    if (chartBuckets.length === 0) return { peak: 0, avg: 0, peakLabel: "—" }
    let peak = -1
    let peakLabel = "—"
    let sum = 0
    for (const bucket of chartBuckets) {
      const val = bucket[key]
      sum += val
      if (val > peak) {
        peak = val
        peakLabel = bucket.fullLabel
      }
    }
    return {
      peak: Math.max(0, peak),
      avg: Math.round(sum / chartBuckets.length),
      peakLabel,
    }
  }, [chartBuckets, chartMetric])

  // Quick solo-platform / solo-account drilldown helpers
  const allPlatformValues = useMemo(() => ANALYTICS_PLATFORMS.map((p) => p.value), [])
  const isAllPlatformsSelected = selectedPlatforms.length === allPlatformValues.length
  const soloPlatform = selectedPlatforms.length === 1 ? selectedPlatforms[0] : null
  const soloAccount = selectedAccounts.length === 1 && accounts.length > 1 ? selectedAccounts[0] : null

  const selectAllScope = useCallback(() => {
    const allIds = accounts
      .filter((acc) => acc.platform && allPlatformValues.includes(acc.platform))
      .map(accountIdOf)
      .filter(Boolean)
    setSelectedPlatforms(allPlatformValues)
    setSelectedAccounts(allIds)
    setGranularityOverride(null)
  }, [accounts, allPlatformValues, accountIdOf])

  const toggleSoloPlatform = useCallback(
    (platform: string) => {
      if (soloPlatform === platform) {
        selectAllScope()
        return
      }
      const platformAccountIds = accounts
        .filter((acc) => acc.platform === platform)
        .map(accountIdOf)
        .filter(Boolean)
      setSelectedPlatforms([platform])
      setSelectedAccounts(platformAccountIds)
      setGranularityOverride(null)
    },
    [soloPlatform, selectAllScope, accounts, accountIdOf]
  )

  const toggleSoloAccount = useCallback(
    (accountId: string) => {
      if (selectedAccounts.length === 1 && selectedAccounts[0] === accountId) {
        selectAllScope()
        return
      }
      const target = accounts.find((acc) => accountIdOf(acc) === accountId)
      if (target?.platform && !selectedPlatforms.includes(target.platform)) {
        setSelectedPlatforms((prev) => [...prev, target.platform!])
      }
      setSelectedAccounts([accountId])
    },
    [selectedAccounts, selectAllScope, accounts, accountIdOf, selectedPlatforms]
  )

  const toggleDrawerPlatform = (platform: string) => {
    setSelectedPlatforms((prev) => {
      const next = prev.includes(platform) ? prev.filter((p) => p !== platform) : [...prev, platform]
      // When adding a platform back, auto-select its accounts so the user sees data immediately
      if (!prev.includes(platform)) {
        const addedIds = accounts
          .filter((acc) => acc.platform === platform)
          .map(accountIdOf)
          .filter(Boolean)
        setSelectedAccounts((curr) => Array.from(new Set([...curr, ...addedIds])))
      }
      return next
    })
  }

  const toggleDrawerAccount = (accountId: string) => {
    setSelectedAccounts((prev) =>
      prev.includes(accountId) ? prev.filter((id) => id !== accountId) : [...prev, accountId]
    )
  }

  const handleExport = async (format: "csv" | "excel") => {
    try {
      const params = new URLSearchParams()
      if (dateRange.start) params.append("startDate", dateRange.start)
      if (dateRange.end) params.append("endDate", dateRange.end)
      params.append("format", format)

      if (selectedPlatforms.length > 0 && selectedPlatforms.length < ANALYTICS_PLATFORMS.length) {
        selectedPlatforms.forEach((p) => params.append("platforms", p))
      }
      if (selectedAccounts.length > 0) {
        selectedAccounts.forEach((a) => params.append("accounts", a))
      }

      const res = await fetch(`/api/analytics/export?${params.toString()}`)
      if (!res.ok) throw new Error(`HTTP ${res.status}`)

      const blob = await res.blob()
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = `prism_analytics_${Date.now()}.${format === "csv" ? "csv" : "xlsx"}`
      document.body.appendChild(link)
      link.click()
      window.URL.revokeObjectURL(url)
      document.body.removeChild(link)

      toast({ title: `报表已导出为 ${format.toUpperCase()}` })
    } catch (error) {
      toast({ variant: "destructive", title: "导出失败", description: String(error) })
    }
  }

  const handleRefresh = () => {
    void refetchAccounts()
    void refetchAnalytics()
  }

  // Drawer filtering & pagination
  const drawerFilteredAccounts = useMemo(() => {
    if (!accountSearchKeyword.trim()) return filteredAccounts
    const keyword = accountSearchKeyword.trim().toLowerCase()
    return filteredAccounts.filter((acc) => {
      const displayName = getAccountDisplayName(acc).toLowerCase()
      const userId = (acc.user_id || "").toLowerCase()
      return displayName.includes(keyword) || userId.includes(keyword)
    })
  }, [filteredAccounts, accountSearchKeyword, getAccountDisplayName])

  const drawerPaginatedAccounts = useMemo(() => {
    const startIndex = (accountDrawerPage - 1) * accountDrawerPerPage
    return drawerFilteredAccounts.slice(startIndex, startIndex + accountDrawerPerPage)
  }, [drawerFilteredAccounts, accountDrawerPage])

  const totalDrawerPages = Math.max(1, Math.ceil(drawerFilteredAccounts.length / accountDrawerPerPage))
  const isRefreshing = accountsFetching || analyticsFetching
  const hasActiveFilter =
    !isAllPlatformsSelected || Boolean(soloAccount) || timePreset !== "all" || contentTypeFilter !== "all"

  const missingPlayCountVideos = Math.max(0, kpis.loadedVideos - kpis.playsCoveredVideos)

  // Quick bar platforms: show platforms that exist in workspace first
  const quickBarPlatforms = useMemo(() => {
    const withAccounts = ANALYTICS_PLATFORMS.filter((p) => (availablePlatformCounts.get(p.value) || 0) > 0)
    return withAccounts.length > 0 ? withAccounts : ANALYTICS_PLATFORMS
  }, [availablePlatformCounts])

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      {/* Executive Page Header */}
      <PageHeader
        eyebrow="PRISM / TELEMETRY · DATA CENTER"
        title="数据中心（视频 + 图文）"
        icon={<BarChart3 className="h-5 w-5" />}
        description={
          kpis.latestUpdatedAt
            ? `跨平台视频与图文内容表现聚合 · 已纳入 ${selectedAccounts.length} 个账号 · 最近同步 ${kpis.latestUpdatedAt}`
            : `跨平台视频与图文内容表现聚合 · 已纳入 ${selectedAccounts.length} 个账号`
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
              onClick={handleRefresh}
              disabled={isRefreshing}
            >
              <RefreshCw className={cn("mr-1.5 h-3.5 w-3.5", isRefreshing && "animate-spin")} />
              刷新
            </Button>

            <Button
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
              onClick={() => setAccountDrawerOpen(true)}
            >
              <FilterIcon className="mr-1.5 h-3.5 w-3.5" />
              筛选账号
              <Badge
                variant="outline"
                className="ml-1.5 border-border bg-card px-1.5 py-0 font-terminal text-[10px] text-foreground"
              >
                {selectedAccounts.length}/{accounts.length}
              </Badge>
            </Button>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={feishuSyncing !== null}
                  className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
                >
                  {feishuSyncing ? (
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="mr-1.5 h-3.5 w-3.5" />
                  )}
                  {feishuSyncing ? "导出飞书…" : "导出报表"}
                  <ChevronDown className="ml-1.5 h-3 w-3 opacity-60" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-48 border-border bg-black p-1 text-foreground">
                <DropdownMenuItem
                  onClick={() => void handleExport("csv")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出 CSV (.csv)
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => void handleExport("excel")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出 Excel (.xlsx)
                </DropdownMenuItem>
                <DropdownMenuSeparator className="bg-border" />
                <DropdownMenuItem
                  onClick={async () => {
                    setFeishuSyncing("bitable")
                    try {
                      const platformMap: Record<string, string> = { wechat: "channels" }
                      const plat = soloPlatform ? (platformMap[soloPlatform] || soloPlatform) : undefined
                      const daysMap: Record<string, number> = { "7d": 7, "30d": 30, "90d": 90, "365d": 365 }
                      const days = daysMap[timePreset] || 30
                      const res = await fetch("/api/v1/official-data/feishu-export", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ target: "bitable", platform: plat, days, reuse_existing: false }),
                      })
                      const json = await res.json().catch(() => ({}))
                      if (!res.ok || json?.success === false || !json?.data?.url) {
                        throw new Error(json?.error || `HTTP ${res.status}`)
                      }
                      setFeishuUrl(json.data.url)
                      toast({
                        title: "已导出至飞书多维表格",
                        description: `${json.data.work_rows ?? 0} 条作品 · ${json.data.daily_rows ?? 0} 天日报`,
                      })
                    } catch (err) {
                      toast({ variant: "destructive", title: "导出飞书多维表格失败", description: String(err) })
                    } finally {
                      setFeishuSyncing(null)
                    }
                  }}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出到飞书多维表格
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={async () => {
                    setFeishuSyncing("sheet")
                    try {
                      const platformMap: Record<string, string> = { wechat: "channels" }
                      const plat = soloPlatform ? (platformMap[soloPlatform] || soloPlatform) : undefined
                      const daysMap: Record<string, number> = { "7d": 7, "30d": 30, "90d": 90, "365d": 365 }
                      const days = daysMap[timePreset] || 30
                      const res = await fetch("/api/v1/official-data/feishu-export", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ target: "sheet", platform: plat, days, reuse_existing: false }),
                      })
                      const json = await res.json().catch(() => ({}))
                      if (!res.ok || json?.success === false || !json?.data?.url) {
                        throw new Error(json?.error || `HTTP ${res.status}`)
                      }
                      setFeishuUrl(json.data.url)
                      toast({
                        title: "已导出至飞书电子表格",
                        description: `${json.data.work_rows ?? 0} 条作品 · ${json.data.daily_rows ?? 0} 天日报`,
                      })
                    } catch (err) {
                      toast({ variant: "destructive", title: "导出飞书电子表格失败", description: String(err) })
                    } finally {
                      setFeishuSyncing(null)
                    }
                  }}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出到飞书电子表格
                </DropdownMenuItem>
                {feishuUrl && (
                  <>
                    <DropdownMenuSeparator className="bg-border" />
                    <DropdownMenuItem asChild className="cursor-pointer text-xs focus:bg-accent">
                      <a href={feishuUrl} target="_blank" rel="noreferrer" className="flex items-center justify-between">
                        <span>打开本次飞书表格</span>
                        <ArrowUpRight className="ml-2 h-3.5 w-3.5 shrink-0 opacity-70" />
                      </a>
                    </DropdownMenuItem>
                  </>
                )}
              </DropdownMenuContent>
            </DropdownMenu>

            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <Link href="/analytics/wechat-mp">
                <Newspaper className="mr-1.5 h-3.5 w-3.5" />
                图文数据采集
              </Link>
            </Button>

            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <Link href="/official-data">
                <Landmark className="mr-1.5 h-3.5 w-3.5" />
                官方创作者中心数据
              </Link>
            </Button>
          </div>
        }
      />

      {/* Unified SaaS Filter Command Bar */}
      <section className="border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/70 px-3 py-2.5">
          {/* Platform Quick Pills */}
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
              平台
            </span>
            <button
              type="button"
              onClick={selectAllScope}
              className={cn(
                "flex h-7 items-center gap-1.5 border border-border px-2.5 text-xs transition-colors",
                isAllPlatformsSelected && !soloAccount
                  ? "bg-primary font-medium text-black hover:bg-primary hover:text-black"
                  : "bg-black text-muted-foreground hover:bg-accent hover:text-foreground"
              )}
            >
              <span>全部平台</span>
              <span
                className={cn(
                  "font-terminal text-[10px]",
                  isAllPlatformsSelected && !soloAccount ? "text-black/70" : "text-muted-foreground"
                )}
              >
                {accounts.length}
              </span>
            </button>
            {quickBarPlatforms.map((platform) => {
              const count = availablePlatformCounts.get(platform.value) || 0
              const isSolo = soloPlatform === platform.value
              return (
                <button
                  key={platform.value}
                  type="button"
                  onClick={() => toggleSoloPlatform(platform.value)}
                  className={cn(
                    "flex h-7 items-center gap-1.5 border border-border px-2.5 text-xs transition-colors",
                    isSolo
                      ? "bg-primary font-medium text-black hover:bg-primary hover:text-black"
                      : "bg-black text-foreground/80 hover:bg-accent hover:text-foreground"
                  )}
                >
                  <Image src={platform.icon} alt={platform.label} width={13} height={13} className="object-contain" />
                  <span>{platform.label}</span>
                  <span
                    className={cn(
                      "font-terminal text-[10px]",
                      isSolo ? "text-black/70" : "text-muted-foreground"
                    )}
                  >
                    {count}
                  </span>
                </button>
              )
            })}
          </div>

          {/* Content Type + Time Range Segmented Control */}
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
                类型
              </span>
              <div className="flex items-center border border-border bg-black p-0.5">
                {(
                  [
                    { value: "all", label: "全部" },
                    { value: "video", label: "视频数据" },
                    { value: "image_text", label: "图文数据" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setContentTypeFilter(opt.value)}
                    className={cn(
                      "px-2.5 py-1 text-[11px] font-medium transition-colors",
                      contentTypeFilter === opt.value
                        ? "bg-primary text-primary-foreground"
                        : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
                周期
              </span>
              <div className="flex flex-wrap items-center border border-border bg-black p-0.5">
              {TIME_PRESETS.map((preset) => (
                <button
                  key={preset.value}
                  type="button"
                  onClick={() => {
                    setTimePreset(preset.value)
                    setGranularityOverride(null)
                    if (preset.value !== "custom") {
                      setStartDate(undefined)
                      setEndDate(undefined)
                    }
                  }}
                  className={cn(
                    "px-2.5 py-1 text-[11px] font-medium transition-colors",
                    timePreset === preset.value
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                  )}
                >
                  {preset.label}
                </button>
              ))}
              </div>
            </div>
          </div>
        </div>

        {/* Custom Date Picker or Active Filter Status Row */}
        {(timePreset === "custom" || hasActiveFilter) && (
          <div className="flex flex-wrap items-center justify-between gap-3 bg-black/50 px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              {timePreset === "custom" && (
                <div className="flex flex-wrap items-center gap-2">
                  <Label className="font-terminal text-[11px] text-muted-foreground">自定义区间</Label>
                  <DatePicker
                    value={startDate}
                    onChange={setStartDate}
                    placeholder="开始日期"
                    className="h-7 w-36 text-xs"
                  />
                  <span className="text-xs text-muted-foreground">至</span>
                  <DatePicker
                    value={endDate}
                    onChange={setEndDate}
                    placeholder="结束日期"
                    className="h-7 w-36 text-xs"
                  />
                </div>
              )}

              {soloPlatform && (
                <Badge
                  variant="outline"
                  className="inline-flex items-center gap-1 border-border bg-card px-2 py-0.5 text-[11px] text-foreground"
                >
                  平台：{getPlatformMeta(soloPlatform).label}
                  <button type="button" onClick={selectAllScope} aria-label="清除平台筛选">
                    <X className="h-3 w-3 text-muted-foreground hover:text-foreground" />
                  </button>
                </Badge>
              )}

              {soloAccount && (
                <Badge
                  variant="outline"
                  className="inline-flex items-center gap-1 border-border bg-card px-2 py-0.5 text-[11px] text-foreground"
                >
                  账号：{accountLookup.get(soloAccount)?.name || soloAccount}
                  <button type="button" onClick={selectAllScope} aria-label="清除账号筛选">
                    <X className="h-3 w-3 text-muted-foreground hover:text-foreground" />
                  </button>
                </Badge>
              )}

              {contentTypeFilter !== "all" && (
                <Badge
                  variant="outline"
                  className="inline-flex items-center gap-1 border-border bg-card px-2 py-0.5 text-[11px] text-foreground"
                >
                  类型：{contentTypeFilter === "video" ? "视频数据" : "图文数据"}
                  <button type="button" onClick={() => setContentTypeFilter("all")} aria-label="清除类型筛选">
                    <X className="h-3 w-3 text-muted-foreground hover:text-foreground" />
                  </button>
                </Badge>
              )}
            </div>

            {hasActiveFilter && (
              <button
                type="button"
                onClick={() => {
                  selectAllScope()
                  setContentTypeFilter("all")
                  setTimePreset("all")
                  setStartDate(undefined)
                  setEndDate(undefined)
                }}
                className="inline-flex items-center gap-1 font-terminal text-[11px] text-muted-foreground hover:text-foreground"
              >
                <RotateCcw className="h-3 w-3" />
                重置全部筛选
              </button>
            )}
          </div>
        )}
      </section>

      {/* Main Content */}
      {selectedPlatforms.length === 0 ? (
        <section className="flex flex-col items-center justify-center border border-border bg-card px-6 py-20 text-center">
          <div className="flex h-12 w-12 items-center justify-center border border-border bg-black">
            <FilterIcon className="h-5 w-5 text-muted-foreground" />
          </div>
          <h3 className="mt-4 text-base font-semibold text-foreground">未选择分析账号</h3>
          <p className="mt-1.5 max-w-md text-xs text-muted-foreground">
            当前没有纳入任何账号进行聚合分析。请点击下方按钮打开账号筛选抽屉，或点击“全部平台”恢复默认视图。
          </p>
          <div className="mt-5 flex items-center gap-2">
            <Button
              size="sm"
              onClick={() => setAccountDrawerOpen(true)}
              className="h-8 bg-primary text-xs text-primary-foreground"
            >
              <FilterIcon className="mr-1.5 h-3.5 w-3.5" />
              选择账号
            </Button>
            {accounts.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                onClick={selectAllScope}
                className="h-8 border-border bg-black text-xs hover:border-border hover:bg-accent"
              >
                全选工作区账号 ({accounts.length})
              </Button>
            )}
          </div>
        </section>
      ) : (
        <>
          {/* KPI Bento Strip */}
          <section
            aria-label="核心数据指标"
            className="grid grid-cols-2 gap-px border border-border bg-border md:grid-cols-3 lg:grid-cols-5"
          >
            <StatsCard
              title="播放总量"
              value={kpis.playsCoveredVideos > 0 || kpis.totalPlays > 0 ? formatCompactNumber(kpis.totalPlays) : "未取得"}
              meta={kpis.avgPlaysCovered !== null ? `场均 ${formatCompactNumber(Math.round(kpis.avgPlaysCovered))}` : undefined}
              sublabel={
                missingPlayCountVideos > 0
                  ? `${kpis.playsCoveredVideos}/${kpis.loadedVideos} 条含播放量`
                  : `覆盖 ${kpis.playsCoveredVideos} 条作品`
              }
              icon={<Play className="h-3.5 w-3.5" />}
              onClick={() => setChartMetric("play")}
              isActive={chartMetric === "play"}
            />

            <StatsCard
              title="总互动量"
              value={formatCompactNumber(kpis.totalInteractions)}
              meta={kpis.engagementRate !== null ? `互动率 ${kpis.engagementRate.toFixed(2)}%` : undefined}
              sublabel={`条均 ${formatCompactNumber(Math.round(kpis.avgInteractions))} · 赞/评/藏/转`}
              icon={<Activity className="h-3.5 w-3.5" />}
              onClick={() => setChartMetric("like")}
              isActive={false}
            />

            <StatsCard
              title="点赞总量"
              value={formatCompactNumber(kpis.totalLikes)}
              meta={
                kpis.totalVideos > 0
                  ? `条均 ${formatCompactNumber(Math.round(kpis.totalLikes / kpis.totalVideos))}`
                  : undefined
              }
              sublabel={`评论 ${formatCompactNumber(kpis.totalComments)} 条`}
              icon={<Heart className="h-3.5 w-3.5" />}
              onClick={() => setChartMetric("like")}
              isActive={chartMetric === "like"}
            />

            <StatsCard
              title="收藏总量"
              value={formatCompactNumber(kpis.totalCollects)}
              meta={kpis.totalShares > 0 ? `分享 ${formatCompactNumber(kpis.totalShares)}` : undefined}
              sublabel={
                kpis.totalVideos > 0
                  ? `条均收藏 ${formatCompactNumber(Math.round(kpis.totalCollects / kpis.totalVideos))}`
                  : "—"
              }
              icon={<Bookmark className="h-3.5 w-3.5" />}
              onClick={() => setChartMetric("collect")}
              isActive={chartMetric === "collect"}
            />

            <StatsCard
              title="作品总数"
              value={kpis.totalVideos.toLocaleString()}
              meta={`${kpis.activePlatformCount} 平台 · ${kpis.activeAccountCount} 账号`}
              sublabel={
                kpis.loadedVideos < kpis.totalVideos
                  ? `明细已加载 ${kpis.loadedVideos}/${kpis.totalVideos} 条`
                  : "已全量加载当前范围明细"
              }
              icon={<VideoIcon className="h-3.5 w-3.5" />}
              onClick={() => setChartMetric("videos")}
              isActive={chartMetric === "videos"}
            />
          </section>

          {/* Trend & Publishing Cadence Chart */}
          <section className="border border-border bg-card">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
                    {METRIC_CONFIG[chartMetric].label}趋势分析
                  </h2>
                  <Badge
                    variant="outline"
                    className="border-border bg-black px-1.5 py-0 font-terminal text-[10px] font-normal text-muted-foreground"
                  >
                    {chartBuckets.length} 个时间桶
                  </Badge>
                </div>
                <p className="mt-0.5 text-[11px] text-muted-foreground">
                  峰值{" "}
                  <span className="font-terminal tabular-nums text-foreground/90">
                    {formatExactNumber(chartStats.peak)}
                    {METRIC_CONFIG[chartMetric].unit}
                  </span>{" "}
                  ({chartStats.peakLabel}) · 桶均值{" "}
                  <span className="font-terminal tabular-nums text-foreground/90">
                    {formatExactNumber(chartStats.avg)}
                    {METRIC_CONFIG[chartMetric].unit}
                  </span>
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {/* Metric switcher */}
                <div className="flex items-center border border-border bg-black p-0.5">
                  {(Object.keys(METRIC_CONFIG) as ChartMetricKey[]).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setChartMetric(key)}
                      className={cn(
                        "px-2.5 py-1 text-[11px] font-medium transition-colors",
                        chartMetric === key
                          ? "bg-primary text-primary-foreground"
                          : "text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {METRIC_CONFIG[key].label}
                    </button>
                  ))}
                </div>

                {/* Granularity switcher */}
                <div className="flex items-center border border-border bg-black p-0.5">
                  {GRANULARITY_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => {
                        setGranularityOverride(opt.value)
                        if (opt.value === "week" && timePreset === "7d") {
                          setTimePreset("90d")
                        } else if (opt.value === "month" && (timePreset === "7d" || timePreset === "30d")) {
                          setTimePreset("365d")
                        }
                      }}
                      className={cn(
                        "px-2 py-1 font-terminal text-[10px] font-medium transition-colors",
                        activeGranularity === opt.value
                          ? "bg-accent text-foreground"
                          : "text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>

                {/* Area / Bar switcher */}
                <div className="flex items-center border border-border bg-black p-0.5">
                  <button
                    type="button"
                    onClick={() => setChartVisualMode("area")}
                    title="面积折线图"
                    className={cn(
                      "flex h-6 w-6 items-center justify-center transition-colors",
                      chartVisualMode === "area"
                        ? "bg-accent text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    )}
                  >
                    <LineChartIcon className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setChartVisualMode("bar")}
                    title="柱状对比图"
                    className={cn(
                      "flex h-6 w-6 items-center justify-center transition-colors",
                      chartVisualMode === "bar"
                        ? "bg-accent text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    )}
                  >
                    <BarChart2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </div>

            {chartMetric === "play" && missingPlayCountVideos > 0 && (
              <div className="flex items-center gap-2 border-b border-border/70 bg-black/50 px-4 py-2 text-[11px] text-muted-foreground">
                <Info className="h-3.5 w-3.5 shrink-0 text-foreground/60" />
                <span>
                  当前筛选中有 <strong className="font-medium text-foreground">{missingPlayCountVideos}</strong>{" "}
                  条作品未取得播放量（例如视频号公开接口不返回播放数），趋势曲线仅汇总已取得播放量的{" "}
                  <strong className="font-medium text-foreground">{kpis.playsCoveredVideos}</strong>{" "}
                  条作品，不以估算值填充。可切换至「点赞 / 收藏 / 发文量」查看全平台覆盖。
                </span>
              </div>
            )}

            <div className="px-4 py-4">
              <AnalyticsChart
                data={chartBuckets}
                dataKey={METRIC_CONFIG[chartMetric].dataKey}
                title={METRIC_CONFIG[chartMetric].label}
                unit={METRIC_CONFIG[chartMetric].unit}
                visualMode={chartVisualMode}
              />
            </div>
          </section>

          {/* Platform Matrix + Top Videos / Account Leaderboard */}
          <PlatformBreakdown
            platforms={platformBreakdown}
            accounts={accountLeaderboard}
            videos={videos}
            activePlatformFilter={soloPlatform}
            activeAccountFilter={soloAccount}
            onTogglePlatformFilter={toggleSoloPlatform}
            onToggleAccountFilter={toggleSoloAccount}
            onSelectVideo={(video) => setSelectedVideo(video)}
          />

          {/* Full Video Data Table */}
          <section className="border border-border bg-card">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
              <div>
                <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
                  作品数据明细
                </h2>
                <p className="mt-0.5 text-[11px] text-muted-foreground">
                  点击任意行或操作图标可展开完整文案与单条作品数据面板
                </p>
              </div>
              <span className="font-terminal text-[11px] tabular-nums text-muted-foreground">
                共 {videos.length.toLocaleString()} 条作品
              </span>
            </div>
            <div className="p-4">
              <VideoDataTable
                data={videos}
                isLoading={isLoading}
                selectedVideo={selectedVideo}
                onSelectVideo={setSelectedVideo}
              />
            </div>
          </section>
        </>
      )}

      {/* Account Selection Drawer */}
      <Sheet open={accountDrawerOpen} onOpenChange={setAccountDrawerOpen}>
        <SheetContent
          side="right"
          className="w-[95vw] overflow-y-auto border-border bg-black text-foreground sm:w-[90vw] sm:max-w-none lg:w-[700px]"
        >
          <SheetHeader className="border-b border-border pb-4 text-left">
            <SheetTitle className="text-foreground">筛选分析账号</SheetTitle>
            <SheetDescription className="text-xs text-muted-foreground">
              {selectedPlatforms.length === 0
                ? "请先选择至少一个平台"
                : `当前平台范围内共 ${filteredAccounts.length} 个账号，已选 ${selectedAccounts.length} 个`}
            </SheetDescription>
          </SheetHeader>

          <div className="mt-5 space-y-4">
            {/* Platform Filter */}
            <div className="space-y-2">
              <Label className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
                平台多选
              </Label>
              <div className="flex flex-wrap gap-1.5">
                {ANALYTICS_PLATFORMS.map((platform) => {
                  const isSelected = selectedPlatforms.includes(platform.value)
                  const count = availablePlatformCounts.get(platform.value) || 0
                  return (
                    <button
                      key={platform.value}
                      type="button"
                      onClick={() => toggleDrawerPlatform(platform.value)}
                      className={cn(
                        "flex items-center gap-1.5 border border-border px-3 py-1.5 text-xs transition-colors",
                        isSelected
                          ? "bg-primary font-medium text-primary-foreground"
                          : "bg-card text-muted-foreground hover:bg-accent hover:text-foreground"
                      )}
                    >
                      <Image src={platform.icon} alt={platform.label} width={14} height={14} className="object-contain" />
                      <span>{platform.label}</span>
                      <span className="font-terminal text-[10px] opacity-65">{count}</span>
                    </button>
                  )
                })}
              </div>
            </div>

            {/* Search */}
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="搜索账号名称或 ID..."
                className="h-8 border-border bg-card pl-8 text-xs text-foreground"
                value={accountSearchKeyword}
                onChange={(e) => {
                  setAccountSearchKeyword(e.target.value)
                  setAccountDrawerPage(1)
                }}
              />
            </div>

            {/* Bulk actions bar */}
            <div className="flex items-center justify-between border border-border bg-card px-3 py-2 text-xs">
              <span className="text-muted-foreground">
                已选择 <strong className="font-terminal text-foreground">{selectedAccounts.length}</strong> /{" "}
                {drawerFilteredAccounts.length} 个账号
              </span>
              <div className="flex items-center gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-xs text-foreground hover:bg-accent"
                  onClick={() => {
                    const allIds = drawerFilteredAccounts.map(accountIdOf).filter(Boolean)
                    setSelectedAccounts(allIds)
                  }}
                >
                  全选
                </Button>
                {selectedAccounts.length > 0 && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                    onClick={() => setSelectedAccounts([])}
                  >
                    清空
                  </Button>
                )}
              </div>
            </div>

            {/* Account list */}
            <div className="overflow-hidden border border-border">
              <div className="grid grid-cols-[36px_44px_1fr_130px_84px_48px] gap-2 border-b border-border bg-card px-3 py-2 font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                <div className="text-center">#</div>
                <div>头像</div>
                <div>账号名称</div>
                <div>账号 ID</div>
                <div>平台</div>
                <div className="text-center">选择</div>
              </div>

              {drawerPaginatedAccounts.length > 0 ? (
                <div className="divide-y divide-border/70">
                  {drawerPaginatedAccounts.map((account, index) => {
                    const accountId = accountIdOf(account)
                    const isSelected = selectedAccounts.includes(accountId)
                    const displayName = getAccountDisplayName(account)
                    const globalIndex = (accountDrawerPage - 1) * accountDrawerPerPage + index + 1
                    const meta = getPlatformMeta(account.platform || "")

                    return (
                      <div
                        key={accountId}
                        onClick={() => toggleDrawerAccount(accountId)}
                        className={cn(
                          "grid cursor-pointer grid-cols-[36px_44px_1fr_130px_84px_48px] items-center gap-2 px-3 py-2.5 transition-colors hover:bg-accent/50",
                          isSelected && "bg-card"
                        )}
                      >
                        <div className="text-center font-terminal text-[11px] text-muted-foreground">{globalIndex}</div>
                        <div className="relative h-8 w-8 border border-border bg-black">
                          {account.avatar ? (
                            <img
                              src={account.avatar}
                              alt={displayName}
                              referrerPolicy="no-referrer"
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <div className="flex h-full w-full items-center justify-center text-xs font-medium text-foreground/70">
                              {displayName.slice(0, 1)}
                            </div>
                          )}
                        </div>
                        <div className="truncate text-xs font-medium text-foreground">{displayName}</div>
                        <div className="truncate font-terminal text-[11px] text-muted-foreground">
                          {account.user_id || account.account_id || "—"}
                        </div>
                        <div className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                          <Image src={meta.icon} alt={meta.label} width={12} height={12} className="object-contain" />
                          <span className="truncate">{meta.label}</span>
                        </div>
                        <div className="flex justify-center">
                          <div
                            className={cn(
                              "flex h-4 w-4 items-center justify-center border border-border transition-colors",
                              isSelected ? "bg-primary text-primary-foreground" : "bg-black"
                            )}
                          >
                            {isSelected && <Check className="h-3 w-3" />}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="py-12 text-center text-xs text-muted-foreground">
                  {selectedPlatforms.length === 0
                    ? "请先在上方选择平台"
                    : accountSearchKeyword
                      ? "没有找到匹配的账号"
                      : "暂无可用账号"}
                </div>
              )}
            </div>

            {/* Pagination */}
            {totalDrawerPages > 1 && (
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span className="font-terminal tabular-nums">
                  显示 {(accountDrawerPage - 1) * accountDrawerPerPage + 1}–
                  {Math.min(accountDrawerPage * accountDrawerPerPage, drawerFilteredAccounts.length)} / 共{" "}
                  {drawerFilteredAccounts.length} 个
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setAccountDrawerPage((p) => Math.max(1, p - 1))}
                    disabled={accountDrawerPage === 1}
                    className="h-7 border-border bg-black px-2 text-xs hover:border-border hover:bg-accent"
                  >
                    上一页
                  </Button>
                  <span className="font-terminal text-xs tabular-nums">
                    {accountDrawerPage} / {totalDrawerPages}
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setAccountDrawerPage((p) => Math.min(totalDrawerPages, p + 1))}
                    disabled={accountDrawerPage === totalDrawerPages}
                    className="h-7 border-border bg-black px-2 text-xs hover:border-border hover:bg-accent"
                  >
                    下一页
                  </Button>
                </div>
              </div>
            )}

            {/* Footer */}
            <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
              <Button variant="ghost" size="sm" onClick={() => setAccountDrawerOpen(false)} className="h-8 text-xs">
                关闭
              </Button>
              <Button
                size="sm"
                onClick={() => setAccountDrawerOpen(false)}
                className="h-8 bg-primary text-xs text-primary-foreground"
              >
                应用筛选 ({selectedAccounts.length})
              </Button>
            </div>
          </div>
        </SheetContent>
      </Sheet>
    </div>
  )
}
