"use client"

import { useCallback, useEffect, useState, useMemo, useRef, Fragment, type ReactNode } from "react"
import { useInfiniteQuery, useQuery } from "@tanstack/react-query"
import { useParams, useRouter } from "next/navigation"
import {
    Video,
    RefreshCw,
    TrendingUp,
    Eye,
    Heart,
    MessageCircle,
    Share2,
    Loader2,
    Calendar,
    BarChart3,
    ArrowUpRight,
    Users,
    Zap,
    Bookmark,
    MessageSquare,
    Coins,
    Star,
    Send,
    Trash2,
    Database
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { useToast } from "@/components/ui/use-toast"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue
} from "@/components/ui/select"
import { PageHeader } from "@/components/layout/page-scaffold"
import { cn } from "@/lib/utils"

const PLATFORMS_CONFIG: Record<string, {
    label: string
    color: string
    stats: { label: string; key: string; icon: any; color: string }[]
    metrics: string[]
}> = {
    douyin: {
        label: "抖音",
        color: "from-black to-black",
        stats: [
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
            { label: "总收藏", key: "collects", icon: Bookmark, color: "text-white" },
            { label: "总分享", key: "shares", icon: Share2, color: "text-white" },
            // { label: "总粉丝数", key: "follower", icon: Users, color: "text-foreground-400" },
        ],
        metrics: ["views", "likes", "comments", "shares", "collects"]
    },
    bilibili: {
        label: "B站",
        color: "from-black to-black",
        stats: [
            // { label: "总粉丝数", key: "follower", icon: Users, color: "text-background-400" },
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
            { label: "总收藏", key: "collects", icon: Star, color: "text-white" },
            { label: "总分享", key: "shares", icon: Share2, color: "text-white" },
            { label: "总硬币", key: "coins", icon: Coins, color: "text-white" },
            { label: "总弹幕", key: "danmaku", icon: MessageSquare, color: "text-white" },


        ],
        metrics: ["views", "likes", "coins", "collects", "danmaku"]
    },
    kuaishou: {
        label: "快手",
        color: "from-black to-black",
        stats: [
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
            { label: "互动率", key: "engagement", icon: Zap, color: "text-white" },
        ],
        metrics: ["views", "likes", "comments", "shares"]
    },
    xiaohongshu: {
        label: "小红书",
        color: "from-black to-black",
        stats: [
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总收藏", key: "collects", icon: Bookmark, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
            { label: "粉丝转化", key: "conversion", icon: Users, color: "text-white" },
        ],
        metrics: ["likes", "collects", "comments", "shares"]
    },
    channels: {
        label: "视频号",
        color: "from-black to-black",
        stats: [
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总转发", key: "shares", icon: Send, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
        ],
        metrics: ["views", "likes", "comments", "shares", "collects"]
    },
    tiktok: {
        label: "TikTok",
        color: "from-black to-black",
        stats: [
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
            { label: "总分享", key: "shares", icon: Share2, color: "text-white" },
            { label: "总收藏", key: "collects", icon: Bookmark, color: "text-white" },
        ],
        metrics: ["views", "likes", "comments", "shares", "collects"]
    },
    youtube: {
        label: "YouTube",
        color: "from-black to-black",
        stats: [
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
        ],
        metrics: ["views", "likes", "comments"]
    },
    weibo: {
        label: "微博",
        color: "from-black to-black",
        stats: [
            { label: "总播放", key: "views", icon: Eye, color: "text-white" },
            { label: "总点赞", key: "likes", icon: Heart, color: "text-white" },
            { label: "总评论", key: "comments", icon: MessageCircle, color: "text-white" },
            { label: "总转发", key: "shares", icon: Send, color: "text-white" },
            { label: "总收藏", key: "collects", icon: Bookmark, color: "text-white" },
        ],
        metrics: ["views", "likes", "comments", "shares", "collects"]
    }
}

type CollectionReport = {
    status: "failed" | "partial" | "empty" | "success"
    success: number
    failed: number
    total: number | null
    errors: string[]
    attemptedAt: string
    recovery?: Array<{ session_id: string; platform: string }>
}

function metricValue(...values: unknown[]): number | null {
    for (const value of values) {
        if ((typeof value !== "number" && typeof value !== "string") || (typeof value === "string" && !value.trim())) continue
        const number = Number(value)
        if (Number.isFinite(number)) return number
    }
    return null
}

function analyticsErrorText(value: unknown): string {
    if (typeof value === "string") return value.slice(0, 2000)
    if (Array.isArray(value)) return value.map(analyticsErrorText).filter(Boolean).join("；")
    if (value && typeof value === "object") {
        const record = value as Record<string, unknown>
        return analyticsErrorText(record.error || record.message || record.detail || record.msg) || JSON.stringify(value).slice(0, 2000)
    }
    return ""
}

function parseCollectionResult(payload: any, httpOk: boolean): CollectionReport {
    const result = payload?.data && typeof payload.data === "object" ? payload.data : payload || {}
    const success = metricValue(result.success, result.ok) ?? 0
    const failed = metricValue(result.failed) ?? 0
    const total = metricValue(result.total) ?? (success + failed || null)
    const errors = (Array.isArray(result.errors) ? result.errors : [])
        .map(analyticsErrorText).filter(Boolean)
    const general = analyticsErrorText(payload?.error || payload?.detail)
    if (general && !errors.includes(general)) errors.unshift(general)
    let status: CollectionReport["status"] = "success"
    if (httpOk && (payload?.code === "no_accounts" || result?.code === "no_accounts" || (total === 0 && failed === 0 && !errors.length && payload?.success !== false))) status = "empty"
    else if (httpOk && success > 0 && (failed > 0 || errors.length > 0 || payload?.success === false)) status = "partial"
    else if (!httpOk || payload?.success === false || (success === 0 && (failed > 0 || errors.length > 0))) status = "failed"
    else if (failed > 0 || errors.length > 0) status = success > 0 ? "partial" : "failed"
    else if (success === 0) {
        status = "failed"
        errors.push("采集响应未确认任何账号成功；不会把已有缓存当作刷新成功。")
    }
    if (status === "failed" && !errors.length) errors.push(analyticsErrorText(payload?.message) || "数据采集失败，后端未提供具体原因。")
    const recovery = (Array.isArray(result.errors) ? result.errors : [])
        .map((entry: any) => entry?.recovery)
        .filter((entry: any) => typeof entry?.session_id === "string" && entry.session_id)
    return { status, success, failed, total, errors, recovery, attemptedAt: new Date().toISOString() }
}

function formatMetric(value: unknown): string {
    const number = metricValue(value)
    if (number === null) return "未取得"
    return number >= 10000 ? (number / 10000).toFixed(1) + "万" : number.toLocaleString()
}

export default function PlatformVideosPage() {
    const params = useParams()
    const platform = (params.platform as string) || "douyin"
    const config = PLATFORMS_CONFIG[platform] || PLATFORMS_CONFIG.douyin
    const isChannels = platform === "channels" || platform === "tencent"

    const { toast } = useToast()
    const { data: workspaceId } = useQuery({
        queryKey: ["analytics-running-workspace"],
        queryFn: async ({ signal }) => {
            const response = await fetch("/api/v1/workspaces/current", { cache: "no-store", signal })
            const value = await response.json()
            if (!response.ok || typeof value?.id !== "string" || !value.id) throw new Error("无法确认当前工作区")
            return value.id as string
        },
        refetchInterval: 5000,
    })
    const [isCollecting, setIsCollecting] = useState(false)
    // 视频号支持选择数据源：创作者后台（含播放量，慢）/ TikHub 公开接口（快，无播放量）/ 自动
    const [dataSource, setDataSource] = useState<"auto" | "creator_center" | "tikhub">("auto")
    const [collectionReport, setCollectionReport] = useState<CollectionReport | null>(null)
    const collectController = useRef<AbortController | null>(null)
    useEffect(() => {
        setCollectionReport(null)
        setIsCollecting(false)
        return () => { collectController.current?.abort(); collectController.current = null }
    }, [platform, workspaceId])
    const [isSheetOpen, setIsSheetOpen] = useState(false)
    const [sheetPage, setSheetPage] = useState(1)
    const [sheetPageSize, setSheetPageSize] = useState(20)
    const [sheetSearch, setSheetSearch] = useState("")
    const [expandedRows, setExpandedRows] = useState<Record<string, boolean>>({})

    // 热门视频分页状态
    const [hotVideosPage, setHotVideosPage] = useState(1)
    const hotVideosPerPage = 20

    // 删除/重抓操作状态
    const [deletingIds, setDeletingIds] = useState<Set<string>>(new Set())
    const [recrawlingIds, setRecrawlingIds] = useState<Set<string>>(new Set())
    const [isFullRecrawl, setIsFullRecrawl] = useState(false)
    const [recrawlJobId, setRecrawlJobId] = useState<string | null>(null)

    useEffect(() => {
        setRecrawlJobId(null)
        setSheetSearch("")
        setSheetPage(1)
        setHotVideosPage(1)
        setExpandedRows({})
    }, [workspaceId, platform])

    // Fetch video data for specific platform
    const { data: videosData, isLoading, error: videosError, refetch } = useQuery({
        queryKey: ["videos", workspaceId, platform],
        enabled: Boolean(workspaceId),
        queryFn: async ({ signal }) => {
            const params = new URLSearchParams()
            params.append("platform", platform)
            // 不设条数上限：库里有多少就展示多少（后端 limit 上限 10000）
            params.append("limit", "10000")

            params.set("workspace_id", workspaceId || "")
            const res = await fetch(`/api/analytics/videos?${params}`, { signal, cache: "no-store" })
            const payload = await res.json().catch(() => null)
            if (!res.ok || !payload || payload.success === false) {
                throw new Error(analyticsErrorText(payload?.error || payload?.detail) || `视频缓存读取失败（HTTP ${res.status}）`)
            }
            return payload
        },
        refetchInterval: 30000,
    })

    const rawVideos = useMemo(() => Array.isArray(videosData?.data) ? videosData.data : [], [videosData?.data])
    const summary = videosData?.summary || null

    const normalizeCoverUrl = useCallback((raw: any) => {
        const url = String(raw || "").trim()
        if (!url) return ""
        if (url.startsWith("//")) return `https:${url}`
        if (url.startsWith("http://")) return `https://${url.slice(7)}`
        return url
    }, [])

    const parseRawData = useCallback((value: any) => {
        if (!value) return null
        if (typeof value === "object") return value
        if (typeof value !== "string") return null
        try {
            return JSON.parse(value)
        } catch {
            return null
        }
    }, [])

    const normalizeVideo = useCallback((video: any) => ({
        ...video,
        metricsUnavailable: video.metrics_unavailable === true || (platform === "bilibili" && !parseRawData(video.rawData || video.raw_data)?.detail?.stat),
        views: video.metrics_unavailable ? null : metricValue(video.views, video.playCount, video.play_count),
        likes: video.metrics_unavailable || (platform === "bilibili" && !parseRawData(video.rawData || video.raw_data)?.detail?.stat) ? null : metricValue(video.likes, video.likeCount, video.like_count),
        comments: video.metrics_unavailable ? null : metricValue(video.comments, video.commentCount, video.comment_count),
        shares: video.metrics_unavailable || (platform === "bilibili" && !parseRawData(video.rawData || video.raw_data)?.detail?.stat) ? null : metricValue(video.shares, video.shareCount, video.share_count),
        collects: video.metrics_unavailable || (platform === "bilibili" && !parseRawData(video.rawData || video.raw_data)?.detail?.stat) ? null : metricValue(video.collects, video.collectCount, video.collect_count, video.favorites),
        coins: metricValue(video.coins, parseRawData(video.rawData || video.raw_data)?.detail?.stat?.coin),
        danmaku: metricValue(video.danmaku, parseRawData(video.rawData || video.raw_data)?.detail?.stat?.danmaku),
        publish_time: video.publish_time || video.publishTime || video.publishDate || video.publish_date || "",
        cover_url: normalizeCoverUrl(
            video.cover_url || video.coverUrl || video.thumbnail || video.pic || video.cover || ""
        ),
        video_url: video.video_url || video.videoUrl || "",
        duration: video.duration || 0,
        author_name: video.author_name || video.accountName || video.account_name || video.author || "",
        author_avatar: video.author_avatar || video.accountAvatar || video.account_avatar || "",
        video_id: video.videoId || video.video_id || video.videoId || "",
        account_id: video.accountId || video.account_id || "",
        account_name: video.accountName || video.account_name || "",
        platform: video.platform || platform,
        status: video.status || "",
        collected_at: video.collectedAt || video.collected_at || video.lastUpdated || video.last_updated || "",
        raw_data: parseRawData(video.raw_data || video.rawData || video.rawData || video.raw_data),
    }), [normalizeCoverUrl, parseRawData, platform])

    const videos = useMemo(() => {
        const mapped = rawVideos.map(normalizeVideo)

        // 去重：同一平台内按标题去重，保留互动表现更优（播放+点赞+评论+收藏+分享加权）的一条。
        // 避免「各平台重复标题」——同一内容由于多账号转/搬运在列表里重复出现。
        const seen = new Map<string, any>()
        const result: any[] = []
        const engagement = (v: any) =>
            (v.views || 0) +
            (v.likes || 0) * 2 +
            (v.comments || 0) * 3 +
            (v.collects || 0) * 2 +
            (v.shares || 0) * 2

        for (const video of mapped) {
            const key = (video.title || "").trim()
            if (!key) {
                result.push(video)
                continue
            }
            if (!seen.has(key)) {
                seen.set(key, video)
                result.push(video)
            } else {
                const existing = seen.get(key)
                if (engagement(video) > engagement(existing)) {
                    const idx = result.findIndex((item) => item === existing)
                    if (idx >= 0) result[idx] = video
                    seen.set(key, video)
                }
            }
        }
        return result
    }, [normalizeVideo, rawVideos])

    const stats = useMemo(() => {
        const fields: Record<string, string> = { views: "totalPlays", likes: "totalLikes", comments: "totalComments", shares: "totalShares", collects: "totalCollects", coins: "totalCoins", danmaku: "totalDanmaku" }
        const totals: Record<string, number | null> = {}
        for (const [field, summaryField] of Object.entries(fields)) {
            // Unknown measurements stay unknown; a partial sum is not a platform total.
            const values = videos.map((video: any) => metricValue(video[field]))
            totals[field] = values.length ? (values.some((value: number | null) => value === null) ? null : values.reduce((sum: number, value: number | null) => sum + (value ?? 0), 0)) : metricValue(summary?.[summaryField])
        }
        const { views, likes, comments, shares } = totals
        totals.engagement = views !== null && views > 0 && likes !== null && comments !== null && shares !== null ? Number(((likes + comments + shares) / views * 100).toFixed(2)) : null
        return totals
    }, [summary, videos])

    const lastCachedAt = useMemo(() => {
        const dates = videos.map((video: any) => Date.parse(video.collected_at)).filter(Number.isFinite)
        return dates.length ? new Date(Math.max(...dates)).toLocaleString() : "未提供缓存时间"
    }, [videos])

    // 多维度评分算法 - 综合考虑播放、点赞、评论、收藏、分享
    const calculateVideoScore = useCallback((video: any) => {
        const weights = {
            views: 0.3,      // 播放量权重30%
            likes: 0.25,     // 点赞权重25%
            comments: 0.2,   // 评论权重20%
            collects: 0.15,  // 收藏权重15%
            shares: 0.1      // 分享权重10%
        }

        // 归一化处理：获取各项最大值
        const maxViews = Math.max(...videos.map((v: any) => v.views || 0), 1)
        const maxLikes = Math.max(...videos.map((v: any) => v.likes || 0), 1)
        const maxComments = Math.max(...videos.map((v: any) => v.comments || 0), 1)
        const maxCollects = Math.max(...videos.map((v: any) => v.collects || 0), 1)
        const maxShares = Math.max(...videos.map((v: any) => v.shares || 0), 1)

        // 计算归一化分数
        const normalizedViews = (video.views || 0) / maxViews
        const normalizedLikes = (video.likes || 0) / maxLikes
        const normalizedComments = (video.comments || 0) / maxComments
        const normalizedCollects = (video.collects || 0) / maxCollects
        const normalizedShares = (video.shares || 0) / maxShares

        // 加权求和
        const score =
            normalizedViews * weights.views +
            normalizedLikes * weights.likes +
            normalizedComments * weights.comments +
            normalizedCollects * weights.collects +
            normalizedShares * weights.shares

        return score
    }, [videos])

    const sortedVideos = useMemo(() => {
        return [...videos].sort((a: any, b: any) => {
            const scoreA = calculateVideoScore(a)
            const scoreB = calculateVideoScore(b)
            return scoreB - scoreA
        })
    }, [calculateVideoScore, videos])

    const detailPages = useInfiniteQuery({
        queryKey: ["video-detail-pages", workspaceId, platform],
        enabled: isSheetOpen && Boolean(workspaceId),
        initialPageParam: 0,
        queryFn: async ({ pageParam, signal }) => {
            const params = new URLSearchParams({
                platform, workspace_id: workspaceId || "", offset: String(pageParam), limit: "100", videos_only: "true",
            })
            const response = await fetch(`/api/analytics/videos?${params}`, { signal, cache: "no-store" })
            const payload = await response.json()
            if (!response.ok || !Array.isArray(payload?.data)) throw new Error(analyticsErrorText(payload?.error) || "明细读取失败")
            return payload.data
        },
        getNextPageParam: (page, _allPages, lastOffset) => page.length === 100 ? lastOffset + 100 : undefined,
        refetchOnWindowFocus: false,
    })
    const detailVideos = useMemo(() => {
        const rows = detailPages.data?.pages
        if (!rows) return sortedVideos
        const unique = new Map<string, any>()
        for (const row of rows.flat()) {
            const video = normalizeVideo(row)
            unique.set(String(row.id ?? video.video_id), video)
        }
        return [...unique.values()]
    }, [detailPages.data, normalizeVideo, sortedVideos])

    const sheetFilteredVideos = useMemo(() => {
        const keyword = sheetSearch.trim().toLowerCase()
        if (!keyword) return detailVideos
        return detailVideos.filter((video: any) => [
            video.title,
            video.video_id,
            video.account_name,
            video.author_name,
        ].some((value) => String(value || "").toLowerCase().includes(keyword)))
    }, [sheetSearch, detailVideos])

    const sheetTotalPages = Math.max(1, Math.ceil(sheetFilteredVideos.length / sheetPageSize))
    const sheetVideos = useMemo(() => {
        const start = (sheetPage - 1) * sheetPageSize
        return sheetFilteredVideos.slice(start, start + sheetPageSize)
    }, [sheetFilteredVideos, sheetPage, sheetPageSize])

    // 热门视频分页逻辑 - 动态左右分配
    const hotVideosTotalPages = Math.max(1, Math.ceil(sortedVideos.length / hotVideosPerPage))
    const hotVideosData = useMemo(() => {
        const start = (hotVideosPage - 1) * hotVideosPerPage
        const pageVideos = sortedVideos.slice(start, start + hotVideosPerPage)

        // 动态分配到左右两栏
        const leftColumn: any[] = []
        const rightColumn: any[] = []

        pageVideos.forEach((video, index) => {
            if (index % 2 === 0) {
                leftColumn.push(video)
            } else {
                rightColumn.push(video)
            }
        })

        return { leftColumn, rightColumn }
    }, [sortedVideos, hotVideosPage, hotVideosPerPage])

    useEffect(() => {
        setSheetPage(1)
    }, [platform, sheetPageSize, sheetSearch, sortedVideos.length])

    const videoCount = videos.length || summary?.totalVideos || 0

    const handleCollect = async () => {
        if (collectController.current) return
        const controller = new AbortController()
        collectController.current = controller
        setIsCollecting(true)
        try {
            const res = await fetch(`/api/analytics/collect/${platform}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ mode: "accounts", platform, ...(isChannels ? { data_source: dataSource } : {}) }),
                signal: controller.signal,
            })
            const payload = await res.json().catch(() => ({ success: false, error: `采集接口返回非 JSON 响应（HTTP ${res.status}）` }))
            const report = parseCollectionResult(payload, res.ok)
            if (controller.signal.aborted) return
            setCollectionReport(report)
            toast({ title: report.status === "failed" ? "数据采集失败" : report.status === "partial" ? "部分账号采集失败" : report.status === "empty" ? "没有可采集账号" : "数据采集完成", description: report.errors[0] || `成功 ${report.success}，失败 ${report.failed}`, variant: report.status === "failed" ? "destructive" : "default" })
            // Only confirmed successful accounts can refresh the displayed cache.
            if (report.success > 0) await refetch()
        } catch (error) {
            if (controller.signal.aborted) return
            const message = error instanceof Error ? error.message : String(error)
            setCollectionReport({ status: "failed", success: 0, failed: 0, total: null, errors: [message], attemptedAt: new Date().toISOString() })
        } finally {
            if (collectController.current === controller) { collectController.current = null; setIsCollecting(false) }
        }
    }

    const formatNumber = formatMetric

    // 删除单条视频缓存（连带其趋势快照）
    const handleDeleteVideo = async (video: any) => {
        const id = String(video.video_id || video.videoId || video.id || "")
        if (!id) {
            toast({ title: "无法删除", description: "该视频缺少标识字段", variant: "destructive" })
            return
        }
        if (!window.confirm(`确定删除「${video.title || id}」的缓存数据吗？将连带删除其历史趋势快照。`)) return
        setDeletingIds(prev => new Set(prev).add(id))
        try {
            const res = await fetch("/api/analytics/videos", {
                method: "DELETE",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ platform, video_ids: [id] }),
            })
            const payload = await res.json().catch(() => null)
            if (!res.ok || !payload || payload.success === false) {
                throw new Error(payload?.error || `删除失败（HTTP ${res.status}）`)
            }
            toast({ title: "已删除", description: payload.message || `已删除「${video.title || id}」` })
            await refetch()
        } catch (error) {
            toast({ title: "删除失败", description: error instanceof Error ? error.message : String(error), variant: "destructive" })
        } finally {
            setDeletingIds(prev => { const next = new Set(prev); next.delete(id); return next })
        }
    }

    // 单条重抓：只针对该视频所属账号启动一次重抓任务
    const handleRecrawlVideo = async (video: any) => {
        const id = String(video.video_id || video.videoId || video.id || "")
        const accountId = String(video.account_id || video.accountId || "")
        if (!accountId) {
            toast({ title: "无法重抓", description: "该视频缺少账号信息", variant: "destructive" })
            return
        }
        setRecrawlingIds(prev => new Set(prev).add(id || accountId))
        try {
            const res = await fetch("/api/analytics/videos", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ platform, account_ids: [accountId] }),
            })
            const payload = await res.json().catch(() => null)
            if (!res.ok || !payload || payload.success === false) {
                throw new Error(payload?.error || `重抓启动失败（HTTP ${res.status}）`)
            }
            toast({ title: "重抓已启动", description: `账号 ${accountId} 的数据重抓进行中，完成后缓存自动更新` })
            await refetch()
        } catch (error) {
            toast({ title: "重抓失败", description: error instanceof Error ? error.message : String(error), variant: "destructive" })
        } finally {
            setRecrawlingIds(prev => { const next = new Set(prev); next.delete(id || accountId); return next })
        }
    }

    // 全量重抓（B站解除页数限制后的全量抓取走此入口）
    const handleFullRecrawl = async () => {
        if (isFullRecrawl || !workspaceId) return
        if (!window.confirm(`确定对 ${config.label} 全量重抓吗？任务在后台执行，逐批落库，页面会随采集进度自动刷新。`)) return
        setIsFullRecrawl(true)
        try {
            const res = await fetch("/api/analytics/videos", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ platform, workspace_id: workspaceId }),
            })
            const payload = await res.json().catch(() => null)
            if (!res.ok || !payload || payload.success === false) {
                throw new Error(payload?.error || `全量重抓启动失败（HTTP ${res.status}）`)
            }
            const jobId = payload.data?.job_id || null
            setRecrawlJobId(jobId)
            toast({ title: "全量重抓已启动", description: jobId ? `任务 ${jobId} 后台执行中` : "后台执行中" })
        } catch (error) {
            toast({ title: "全量重抓失败", description: error instanceof Error ? error.message : String(error), variant: "destructive" })
        } finally {
            setIsFullRecrawl(false)
        }
    }

    // 全量重抓任务进度轮询（页面缓存每 30s 自动 refetch，这里只补任务结束提示）
    useEffect(() => {
        if (!recrawlJobId) return
        const timer = setInterval(async () => {
            try {
                const res = await fetch(`/api/analytics/videos?recrawl_job_id=${encodeURIComponent(recrawlJobId)}`)
                const payload = await res.json().catch(() => null)
                const status = payload?.data?.status
                if (status && status !== "running") {
                    clearInterval(timer)
                    setRecrawlJobId(null)
                    const result = payload?.data?.result || {}
                    toast({
                        title: status === "failed" ? "全量重抓失败" : status === "partial" ? "全量重抓部分完成" : "全量重抓完成",
                        description: status === "failed"
                            ? (result.error || "任务执行失败")
                            : `更新 ${result.videos_updated ?? "?"} 条视频${result.failed ? `；${result.failed} 个账号未完成` : ""}`,
                        variant: status === "failed" ? "destructive" : "default",
                    })
                    await refetch()
                }
            } catch { /* 轮询失败静默，下轮重试 */ }
        }, 15000)
        return () => clearInterval(timer)
    }, [recrawlJobId, refetch, toast])

    const formatDuration = (value: number) => {
        if (!value) return "-"
        const totalSeconds = value > 1000 ? Math.round(value / 1000) : Math.round(value)
        const minutes = Math.floor(totalSeconds / 60)
        const seconds = totalSeconds % 60
        return `${minutes}:${String(seconds).padStart(2, "0")}`
    }

    const rowKey = (video: any, index: number) =>
        String(video.video_id || video.videoId || video.id || `${video.platform || "video"}-${index}`)

    const toggleRow = (key: string) => {
        setExpandedRows((prev) => ({ ...prev, [key]: !prev[key] }))
    }

    const formatValue = (value: any) => {
        if (value === null || value === undefined || value === "") return "-"
        if (typeof value === "number") return formatNumber(value)
        if (typeof value === "boolean") return value ? "true" : "false"
        if (typeof value === "object") return JSON.stringify(value)
        return String(value)
    }

    // 打开视频链接
    const handleOpenVideo = (video: any) => {
        const videoUrl = video.video_url || video.videoUrl
        if (videoUrl) {
            window.open(videoUrl, '_blank', 'noopener,noreferrer')
        } else {
            toast({
                title: "无法打开",
                description: "该视频没有可用的链接",
                variant: "destructive"
            })
        }
    }

    const extractExtraFields = (video: any) => {
        const raw = video.raw_data || {}
        if (!raw || typeof raw !== "object") return []

        if (video.platform === "bilibili") {
            return [
                { label: "BV号", value: raw.bvid || video.video_id },
                { label: "AV号", value: raw.aid },
                { label: "作者", value: raw.author },
                { label: "作者MID", value: raw.mid },
                { label: "分区ID", value: raw.typeid },
                { label: "时长", value: raw.length },
                { label: "简介", value: raw.description },
                { label: "弹幕", value: raw.video_review || raw.danmaku },
                { label: "硬币", value: raw.coins || raw.coin },
                { label: "收藏", value: raw.favorites },
                { label: "分享", value: raw.share },
            ].filter((item) => item.value !== undefined && item.value !== null && item.value !== "")
        }

        if (video.platform === "douyin") {
            const author = raw.author || {}
            const music = raw.music || {}
            const stats = raw.statistics || {}
            return [
                { label: "抖音号", value: author.unique_id || author.short_id || author.sec_uid },
                { label: "作者昵称", value: author.nickname },
                { label: "作者ID", value: author.uid },
                { label: "音乐", value: music.title },
                { label: "音乐作者", value: music.author },
                { label: "时长", value: raw.duration },
                { label: "分享链接", value: raw.share_url },
                { label: "播放", value: stats.play_count || stats.play_count_v2 },
                { label: "点赞", value: stats.digg_count },
                { label: "评论", value: stats.comment_count },
                { label: "收藏", value: stats.collect_count },
                { label: "分享", value: stats.share_count },
            ].filter((item) => item.value !== undefined && item.value !== null && item.value !== "")
        }

        return Object.keys(raw).slice(0, 12).map((key) => ({
            label: key,
            value: (raw as any)[key]
        }))
    }

    return (
        <div className="space-y-3 px-3 py-3 md:px-5 md:py-4 animate-in fade-in duration-500">
            <PageHeader
                title={`${config.label} 数据分析`}
                description={`针对 ${config.label} 平台的视频表现进行深度追踪与对比`}
                actions={
                    <div className="flex items-center gap-3">
                        <Button
                            variant="outline"
                            onClick={() => setIsSheetOpen(true)}
                            className="h-8 border-border bg-card/40 px-2.5 text-xs text-foreground hover:bg-card/60"
                        >
                            <BarChart3 className="mr-1.5 h-3.5 w-3.5" />
                            明细表格
                        </Button>
                        {isFullRecrawl || recrawlJobId ? (
                            <Button
                                variant="outline"
                                disabled
                                className="h-8 border-border bg-card/40 px-2.5 text-xs text-foreground"
                            >
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                {recrawlJobId ? "全量重抓中..." : "启动中..."}
                            </Button>
                        ) : (
                            <Button
                                variant="outline"
                                onClick={handleFullRecrawl}
                                className="h-8 border-border bg-card/40 px-2.5 text-xs text-foreground hover:bg-card/60"
                            >
                                <Database className="mr-1.5 h-3.5 w-3.5" />
                                全量重抓
                            </Button>
                        )}
                        {isChannels && (
                            <Select value={dataSource} onValueChange={(v) => setDataSource(v as typeof dataSource)}>
                                <SelectTrigger className="h-8 w-[168px] border-border bg-card/40 px-2.5 text-xs text-foreground">
                                    <SelectValue placeholder="数据源" />
                                </SelectTrigger>
                                <SelectContent>
                                    <SelectItem value="auto">自动（后台优先，失败回退）</SelectItem>
                                    <SelectItem value="creator_center">创作者后台（含播放量·慢）</SelectItem>
                                    <SelectItem value="tikhub">TikHub 公开（快·无播放量）</SelectItem>
                                </SelectContent>
                            </Select>
                        )}
                        <Button
                            onClick={handleCollect}
                            disabled={isCollecting}
                            className={cn(
                                "h-8 bg-gradient-to-r px-2.5 text-xs text-foreground shadow-none transition-all duration-300",
                                config.color
                            )}
                        >
                            {isCollecting ? (
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                            ) : (
                                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                            )}
                            {isCollecting ? "同步中..." : "刷新数据"}
                        </Button>
                    </div>
                }
            />

            <div className="border border-border bg-card/40 p-3 text-xs space-y-2" aria-live="polite">
                <p className="text-muted-foreground">当前展示：已保存的历史缓存 · 最近缓存时间：{lastCachedAt}。刷新失败不会更新缓存时间，发布时间不代表采集时间。</p>
                {videosError && <p role="alert" className="text-destructive">视频缓存读取失败：{videosError instanceof Error ? videosError.message : String(videosError)}</p>}
                {collectionReport && <div role={collectionReport.status === "failed" || collectionReport.status === "partial" ? "alert" : "status"} className="space-y-2">
                    <p className="font-medium">{collectionReport.status === "failed" ? "本次采集失败；以下仍为原缓存，不是最新数据。" : collectionReport.status === "partial" ? "本次部分成功；失败账号仍保留原缓存。" : collectionReport.status === "empty" ? "没有可采集账号，请先添加并登录平台账号。" : "本次采集完成；仅成功账号的缓存已更新。"}</p>
                    <p>本次尝试：{new Date(collectionReport.attemptedAt).toLocaleString()} · 成功 {collectionReport.success}，失败 {collectionReport.failed}{collectionReport.total !== null ? `，共 ${collectionReport.total} 个账号` : ""}</p>
                    {collectionReport.errors.length > 0 && <ul className="list-disc pl-4 space-y-1 break-words">{collectionReport.errors.map((message, index) => <li key={index}>{message}</li>)}</ul>}
                    {collectionReport.recovery?.map((entry) => <Button key={entry.session_id} variant="outline" size="sm" onClick={() => {
                        sessionStorage.setItem("prism-active-browser", JSON.stringify({ id: entry.session_id, platform: entry.platform, kind: "creator" }))
                        window.dispatchEvent(new Event("prism-browser-open"))
                    }}>打开账号浏览器检查登录 / 验证</Button>)}
                    {collectionReport.status !== "success" && <Button variant="outline" size="sm" disabled={isCollecting} onClick={handleCollect}>{isCollecting ? "正在重试…" : "重试采集"}</Button>}
                </div>}
            </div>

            {/* Platform Banner Header - Unique Design element */}
            <div className={cn(
                "relative overflow-hidden border-y border-border bg-gradient-to-br px-4 py-4",
                config.color,
                "opacity-90"
            )}>
                <div className="relative z-10 flex flex-col md:flex-row md:items-center justify-between gap-3">
                    <div className="space-y-1">
                        <div className="flex items-center gap-2 text-[10px] uppercase tracking-[0.16em] text-foreground/45">
                            <Video className="h-3.5 w-3.5 text-foreground/70" />
                            <span>OVERVIEW / {config.label}</span>
                        </div>
                        <p className="text-xs text-foreground/60 max-w-md">
                            {videoCount} 个视频 · 核心互动指标与传播趋势
                        </p>
                    </div>

                    <div className="grid grid-cols-2 gap-px border border-border/50 bg-border/50 md:flex md:gap-px">
                        <div className="bg-black/80 backdrop-blur-md px-3 py-2 min-w-[120px]">
                            <p className="text-[10px] text-muted-foreground mb-0.5">缓存总播放（非今日新增）</p>
                            <div className="flex items-baseline gap-2">
                                <span className="text-base font-bold text-foreground">{formatNumber(stats.views)}</span>
                                <Badge className="bg-black text-foreground border-0 text-[9px] h-3.5">
                                    <ArrowUpRight className="h-2.5 w-2.5 mr-0.5" />
                                    {videoCount}个
                                </Badge>
                            </div>
                        </div>
                        <div className="bg-black/80 backdrop-blur-md px-3 py-2 min-w-[120px]">
                            <p className="text-[10px] text-muted-foreground mb-0.5">平均互动率</p>
                            <div className="flex items-baseline gap-2">
                                <span className="text-base font-bold text-foreground">{stats.engagement === null ? "未取得" : `${stats.engagement}%`}</span>
                                <Zap className="h-3 w-3 text-white" />
                            </div>
                        </div>
                    </div>
                </div>

                {/* Background decorative elements */}
                <div className="absolute -right-20 -top-20 h-64 w-64 rounded-full bg-black blur-3xl" />
                <div className="absolute -left-20 -bottom-20 h-64 w-64 rounded-full bg-card/10 blur-3xl" />
            </div>

            {/* Dynamic Stats Grid */}
            <div className="grid grid-cols-2 gap-px border border-border/60 bg-border/60 md:grid-cols-3 lg:grid-cols-5">
                {config.stats.map((item, idx) => (
                    <Card key={idx} className="bg-card/30 border-0 group hover:bg-card/50 transition-colors duration-200">
                        <CardHeader className="flex flex-row items-center justify-between space-y-0 p-3 pb-1">
                            <CardTitle className="text-xs font-medium text-muted-foreground group-hover:text-foreground transition-colors">
                                {item.label}
                            </CardTitle>
                            <div className={cn("p-1 bg-card/60", item.color)}>
                                <item.icon className="h-3.5 w-3.5" />
                            </div>
                        </CardHeader>
                        <CardContent className="p-3 pt-0">
                            <div className="text-xl font-bold text-foreground">
                                {formatNumber(stats[item.key])}
                            </div>
                            <p className="text-[10px] text-foreground/40 mt-0.5 flex items-center gap-1">
                                <TrendingUp className="h-2.5 w-2.5" />
                                缓存汇总 · 未取得指标不记为 0
                            </p>
                        </CardContent>
                    </Card>
                ))}
            </div>

            {/* Main Content Area - 热门视频双栏布局 */}
            <Card className="bg-card/30 border-border overflow-hidden">
                <CardHeader className="border-b border-border/20 bg-card/20 p-3">
                    <div className="flex items-center justify-between">
                        <div>
                            <CardTitle className="text-sm text-foreground">热门视频排行</CardTitle>
                            <CardDescription className="text-xs text-foreground/40">按综合互动表现排序</CardDescription>
                        </div>
                    </div>
                </CardHeader>
                <CardContent className="p-3">
                    {isLoading ? (
                        <div className="flex items-center justify-center py-20">
                            <Loader2 className="h-8 w-8 animate-spin text-foreground/20" />
                        </div>
                    ) : sortedVideos.length === 0 ? (
                        <div className="flex flex-col items-center justify-center py-20 text-foreground/20 italic">
                            <p>暂无视频数据，请尝试同步</p>
                        </div>
                    ) : (
                        <>
                            {/* 双栏布局 */}
                            <div className="grid md:grid-cols-2 gap-px mb-3 bg-border/50">
                                {hotVideosData.leftColumn.flatMap((video: any, idx: number) =>
                                    [video, hotVideosData.rightColumn[idx]].filter(Boolean)
                                ).map((video: any, idx: number) => (
                                        <div key={video.video_id || idx} data-testid="hot-video-card" className="group h-full min-h-32 flex items-start gap-2 p-2 bg-card/30 hover:bg-card/50 transition-colors border border-transparent hover:border-border/70">
                                            <div className="relative shrink-0">
                                                <img
                                                    src={video.cover_url || "/placeholder-video.svg"}
                                                    className="w-20 h-28 object-cover border border-border"
                                                    alt=""
                                                />
                                                <div className="absolute top-0 left-0 bg-black/80 px-1 py-0.5 text-[9px] text-foreground/90 font-bold">
                                                    #{(hotVideosPage - 1) * hotVideosPerPage + idx + 1}
                                                </div>
                                            </div>
                                            <div className="flex-1 min-w-0 flex flex-col">
                                                <h4 className="text-xs text-foreground font-medium line-clamp-2 min-h-8 leading-snug mb-1">
                                                    {video.title || "未命名视频"}
                                                </h4>
                                                <div className="flex items-center gap-1.5 mb-1 text-[10px] text-muted-foreground">
                                                    {video.author_avatar ? (
                                                        <img
                                                            src={video.author_avatar}
                                                            className="h-3 w-3 rounded-full object-cover border border-border/70"
                                                            alt=""
                                                        />
                                                    ) : (
                                                        <div className="h-3 w-3 rounded-full bg-black" />
                                                    )}
                                                    <span className="truncate">{video.author_name || "作者未填写"}</span>
                                                </div>

                                                {/* 详细数据展示 - 横向一排 */}
                                                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mb-1">
                                                    <div className="flex items-center gap-1">
                                                        <span className="text-[9px] text-muted-foreground">播放</span>
                                                        <span className="text-[11px] font-medium text-foreground">{formatNumber(video.views)}</span>
                                                    </div>
                                                    <div className="flex items-center gap-1">
                                                        <span className="text-[9px] text-muted-foreground">点赞</span>
                                                        <span className="text-[11px] font-medium text-foreground">{video.metricsUnavailable ? "未取得" : formatNumber(video.likes)}</span>
                                                    </div>
                                                    <div className="flex items-center gap-1">
                                                        <span className="text-[9px] text-muted-foreground">评论</span>
                                                        <span className="text-[11px] font-medium text-foreground">{formatNumber(video.comments)}</span>
                                                    </div>
                                                    <div className="flex items-center gap-1">
                                                        <span className="text-[9px] text-muted-foreground">收藏</span>
                                                        <span className="text-[11px] font-medium text-foreground">{video.metricsUnavailable ? "未取得" : formatNumber(video.collects)}</span>
                                                    </div>
                                                    <div className="flex items-center gap-1">
                                                        <span className="text-[9px] text-muted-foreground">分享</span>
                                                        <span className="text-[11px] font-medium text-foreground">{video.metricsUnavailable ? "未取得" : formatNumber(video.shares)}</span>
                                                    </div>
                                                    <Button
                                                        size="sm"
                                                        variant="ghost"
                                                        onClick={() => handleRecrawlVideo(video)}
                                                        disabled={recrawlingIds.has(String(video.video_id || video.videoId || video.id || video.account_id || ""))}
                                                        className="h-6 w-6 p-0 hover:bg-accent/50 ml-auto"
                                                        title="重抓该视频账号的数据"
                                                    >
                                                        <RefreshCw className={cn("h-3.5 w-3.5 text-muted-foreground group-hover:text-foreground transition-colors", recrawlingIds.has(String(video.video_id || "")) && "animate-spin")} />
                                                    </Button>
                                                    <Button
                                                        size="sm"
                                                        variant="ghost"
                                                        onClick={() => handleDeleteVideo(video)}
                                                        disabled={deletingIds.has(String(video.video_id || video.videoId || video.id || ""))}
                                                        className="h-6 w-6 p-0 hover:bg-destructive/20"
                                                        title="删除该视频的缓存数据"
                                                    >
                                                        {deletingIds.has(String(video.video_id || "")) ? (
                                                            <Loader2 className="h-3.5 w-3.5 animate-spin text-destructive" />
                                                        ) : (
                                                            <Trash2 className="h-3.5 w-3.5 text-muted-foreground hover:text-destructive transition-colors" />
                                                        )}
                                                    </Button>
                                                    <Button
                                                        size="sm"
                                                        variant="ghost"
                                                        onClick={() => handleOpenVideo(video)}
                                                        className="h-6 w-6 p-0 hover:bg-accent/50"
                                                        title="在浏览器中打开"
                                                    >
                                                        <ArrowUpRight className="h-3.5 w-3.5 text-muted-foreground group-hover:text-foreground transition-colors" />
                                                    </Button>
                                                </div>

                                                <div className="text-[10px] text-foreground/30 truncate">
                                                    {video.publish_time || "刚刚"}
                                                </div>
                                            </div>
                                        </div>
                                ))}
                            </div>

                            {/* 分页控件 */}
                            <div className="flex items-center justify-center gap-2 pt-4 border-t border-border/20">
                                <Button
                                    variant="outline"
                                    size="sm"
                                    disabled={hotVideosPage <= 1}
                                    onClick={() => setHotVideosPage(prev => Math.max(1, prev - 1))}
                                    className="border-border bg-card/40 hover:bg-card/60"
                                >
                                    上一页
                                </Button>
                                <span className="text-sm text-muted-foreground">
                                    第 {hotVideosPage} / {hotVideosTotalPages} 页
                                </span>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    disabled={hotVideosPage >= hotVideosTotalPages}
                                    onClick={() => setHotVideosPage(prev => Math.min(hotVideosTotalPages, prev + 1))}
                                    className="border-border bg-card/40 hover:bg-card/60"
                                >
                                    下一页
                                </Button>
                            </div>
                        </>
                    )}
                </CardContent>
            </Card>

            {/* Sheet for Full Data Table */}
            <Sheet open={isSheetOpen} onOpenChange={setIsSheetOpen}>
                <SheetContent className="w-full sm:max-w-5xl bg-card border-border text-foreground">
                    <SheetHeader className="pb-6 border-b border-border">
                        <SheetTitle className="text-2xl text-foreground">{config.label} 视频数据全集</SheetTitle>
                        <SheetDescription>查看所有监测到的视频元数据、互动指标及发布状态</SheetDescription>
                        <div className="mt-4 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                            <Input
                                value={sheetSearch}
                                onChange={(event) => setSheetSearch(event.target.value)}
                                placeholder="搜索视频、账号或 ID"
                                aria-label="搜索视频数据"
                                className="h-8 w-64 border-border/70 bg-card text-xs text-foreground"
                            />
                            <span>每页显示</span>
                            <Select value={String(sheetPageSize)} onValueChange={(value) => setSheetPageSize(Number(value))}>
                                <SelectTrigger className="h-8 w-20 border-border/70 bg-card text-foreground">
                                    <SelectValue />
                                </SelectTrigger>
                                <SelectContent>
                                    {[10, 20, 50, 100].map((size) => (
                                        <SelectItem key={size} value={String(size)}>{size}</SelectItem>
                                    ))}
                                </SelectContent>
                            </Select>
                            <span>{detailPages.hasNextPage ? "已加载 " : "共 "}{sheetFilteredVideos.length} 条{detailPages.isError ? " · 明细加载失败" : ""}</span>
                        </div>
                    </SheetHeader>

                    <div className="mt-6 flex flex-col h-full overflow-hidden pb-10">
                        <ScrollArea className="flex-1">
                            <Table>
                                <TableHeader className="sticky top-0 bg-card z-10 border-b border-border">
                                    <TableRow className="border-border hover:bg-card">
                                        <TableHead className="w-[300px]">视频内容</TableHead>
                                        <TableHead>播放</TableHead>
                                        <TableHead>点赞</TableHead>
                                        <TableHead>评论</TableHead>
                                        <TableHead>收藏</TableHead>
                                        <TableHead>分享</TableHead>
                                        <TableHead>时长</TableHead>
                                        <TableHead>链接</TableHead>
                                        <TableHead>状态</TableHead>
                                        <TableHead>更多</TableHead>
                                        <TableHead className="text-right">发布时间</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {sheetVideos.length === 0 ? (
                                        <TableRow>
                                            <TableCell colSpan={11} className="h-40 text-center text-sm text-muted-foreground">
                                                {isLoading
                                                    ? "正在加载视频数据…"
                                                    : sheetSearch
                                                        ? "没有匹配的视频数据"
                                                        : "暂无视频数据，请先同步该平台账号数据"}
                                            </TableCell>
                                        </TableRow>
                                    ) : sheetVideos.map((v: any, i: number) => {
                                        const key = rowKey(v, i)
                                        const extras = extractExtraFields(v)
                                        const rawJson = v.raw_data ? JSON.stringify(v.raw_data, null, 2) : ""
                                        const isExpanded = !!expandedRows[key]
                                        return (
                                            <Fragment key={key}>
                                                <TableRow className="border-border hover:bg-accent/40 group">
                                                    <TableCell>
                                                        <div className="flex items-center gap-3">
                                                            <img src={v.cover_url} className="h-10 w-8 rounded object-cover border border-border" alt="" />
                                                            <div className="min-w-0">
                                                                <span className="font-medium line-clamp-1">{v.title}</span>
                                                                <div className="mt-1 flex items-center gap-2 text-[11px] text-muted-foreground">
                                                                    {v.author_avatar ? (
                                                                        <img
                                                                            src={v.author_avatar}
                                                                            className="h-3.5 w-3.5 rounded-full object-cover border border-border/70"
                                                                            alt=""
                                                                        />
                                                                    ) : (
                                                                        <div className="h-3.5 w-3.5 rounded-full bg-black" />
                                                                    )}
                                                                    <span className="truncate">{v.author_name || "作者未填写"}</span>
                                                                </div>
                                                            </div>
                                                        </div>
                                                    </TableCell>
                                                    <TableCell className="font-mono text-xs">{formatNumber(v.views)}</TableCell>
                                                    <TableCell className="font-mono text-xs">{formatNumber(v.likes)}</TableCell>
                                                    <TableCell className="font-mono text-xs">{formatNumber(v.comments)}</TableCell>
                                                    <TableCell className="font-mono text-xs">{formatNumber(v.collects)}</TableCell>
                                                    <TableCell className="font-mono text-xs">{formatNumber(v.shares)}</TableCell>
                                                    <TableCell className="font-mono text-xs">{formatDuration(v.duration)}</TableCell>
                                                    <TableCell className="text-xs">
                                                        {v.video_url ? (
                                                            <a
                                                                href={v.video_url}
                                                                target="_blank"
                                                                rel="noreferrer"
                                                                className="inline-flex items-center gap-1 text-foreground/70 hover:text-foreground"
                                                            >
                                                                查看
                                                                <ArrowUpRight className="h-3.5 w-3.5" />
                                                            </a>
                                                        ) : (
                                                            <span className="text-foreground/30">-</span>
                                                        )}
                                                    </TableCell>
                                                    <TableCell>
                                                        <Badge variant="outline" className="bg-black text-white border-0">在线</Badge>
                                                    </TableCell>
                                                    <TableCell>
                                                        <Button
                                                            variant="ghost"
                                                            size="sm"
                                                            className="h-7 px-2 text-xs text-foreground/70 hover:text-foreground"
                                                            onClick={() => toggleRow(key)}
                                                        >
                                                            {isExpanded ? "收起" : "详情"}
                                                        </Button>
                                                    </TableCell>
                                                    <TableCell className="text-right text-xs text-foreground/40">{v.publish_time}</TableCell>
                                                </TableRow>
                                                {isExpanded && (
                                                    <TableRow className="border-border bg-card/40">
                                                        <TableCell colSpan={11} className="p-4">
                                                            <div className="grid gap-4 md:grid-cols-3">
                                                                <div className="space-y-2">
                                                                    <div className="text-xs text-muted-foreground">基础字段</div>
                                                                    <div className="grid grid-cols-2 gap-2 text-xs text-foreground/80">
                                                                        <div>视频ID</div>
                                                                        <div className="text-muted-foreground">{formatValue(v.video_id)}</div>
                                                                        <div>账号</div>
                                                                        <div className="text-muted-foreground">{formatValue(v.account_name || v.account_id)}</div>
                                                                        <div>平台</div>
                                                                        <div className="text-muted-foreground">{formatValue(v.platform)}</div>
                                                                        <div>状态</div>
                                                                        <div className="text-muted-foreground">{formatValue(v.status)}</div>
                                                                        <div>采集时间</div>
                                                                        <div className="text-muted-foreground">{formatValue(v.collected_at)}</div>
                                                                    </div>
                                                                </div>
                                                                <div className="space-y-2">
                                                                    <div className="text-xs text-muted-foreground">平台字段</div>
                                                                    <div className="grid grid-cols-2 gap-2 text-xs text-foreground/80">
                                                                        {extras.length > 0 ? (
                                                                            extras.map((item, idx) => (
                                                                                <div key={`${key}-extra-${idx}`} className="contents">
                                                                                    <div>{item.label}</div>
                                                                                    <div className="text-muted-foreground">{formatValue(item.value)}</div>
                                                                                </div>
                                                                            ))
                                                                        ) : (
                                                                            <div className="text-foreground/40">无更多字段</div>
                                                                        )}
                                                                    </div>
                                                                </div>
                                                                <div className="space-y-2">
                                                                    <div className="text-xs text-muted-foreground">原始数据</div>
                                                                    <pre className="max-h-56 overflow-auto rounded-lg bg-card/60 p-3 text-[10px] leading-relaxed text-foreground/70">
                                                                        {rawJson || "{}"}
                                                                    </pre>
                                                                </div>
                                                            </div>
                                                        </TableCell>
                                                    </TableRow>
                                                )}
                                            </Fragment>
                                        )
                                    })}
                                </TableBody>
                            </Table>
                        </ScrollArea>
                        <div className="mt-2 flex shrink-0 items-center justify-center gap-2 border-t border-border/60 pt-2 text-xs text-muted-foreground">
                            <Button
                                variant="ghost"
                                size="sm"
                                className="h-7 px-2 text-xs"
                                disabled={sheetPage <= 1}
                                onClick={() => setSheetPage((prev) => Math.max(1, prev - 1))}
                            >
                                上一页
                            </Button>
                            <span>{sheetPage} / {sheetTotalPages}</span>
                            {detailPages.hasNextPage && <Button variant="outline" size="sm" className="h-7 text-xs"
                                disabled={detailPages.isFetchingNextPage} onClick={() => void detailPages.fetchNextPage()}>
                                {detailPages.isFetchingNextPage ? "正在加载…" : "继续加载历史明细"}
                            </Button>}
                            <Button
                                variant="ghost"
                                size="sm"
                                className="h-7 px-2 text-xs"
                                disabled={sheetPage >= sheetTotalPages}
                                onClick={() => setSheetPage((prev) => Math.min(sheetTotalPages, prev + 1))}
                            >
                                下一页
                            </Button>
                        </div>
                    </div>
                </SheetContent>
            </Sheet>
        </div>
    )
}

function ScrollArea({ children, className }: { children: ReactNode; className?: string }) {
    return (
        <div className={cn("overflow-auto", className)}>
            {children}
        </div>
    )
}
