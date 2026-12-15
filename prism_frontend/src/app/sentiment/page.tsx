"use client"

import { useCallback, useEffect, useState } from "react"
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  EyeOff,
  Loader2,
  MessageCircle,
  MessageSquareWarning,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  Sparkles,
  Trash2,
} from "lucide-react"
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useToast } from "@/components/ui/use-toast"
import { isModuleVisible } from "@/lib/module-visibility"
import { SentimentUtilities } from "./sentiment-utilities"

type SentimentTopic = {
  id: number
  name: string
  keywords: string[]
  negative_words: string[]
  platforms: string[]
  source_mode: string
  enabled: boolean
  watch_enabled?: boolean
  watch_interval?: number
  watch_last_status?: string | null
  last_crawled_at: string | null
  item_count: number
  negative_count: number
}

type SentimentOverview = {
  summary: {
    total: number
    positive: number
    neutral: number
    negative: number
    high_risk: number
    total_engagement: number
  }
  daily: Array<{
    day: string
    positive: number
    neutral: number
    negative: number
    total: number
  }>
  by_platform: Array<{
    platform: string
    total: number
    negative: number
    engagement: number
  }>
  readiness: {
    douyin_browser_ready: boolean
    xiaohongshu_browser_ready: boolean
    tikhub_backup_ready: boolean
  }
}

type SentimentItem = {
  id: number
  topic_id: number | null
  platform: string
  keyword: string
  item_id: string
  title: string
  content: string
  author_name: string
  url: string
  publish_time: string | null
  likes: number
  comments: number
  shares: number
  collects: number
  sentiment: "positive" | "neutral" | "negative"
  risk_level: "high" | "medium" | "low"
  matched_risk_words: string[]
  status: "new" | "reviewed" | "ignored"
  crawl_source: string
  collected_at: string
}

const PLATFORM_NAMES: Record<string, string> = {
  douyin: "抖音",
  xiaohongshu: "小红书",
  bilibili: "B站",
  kuaishou: "快手",
}

const SELECTABLE_SENTIMENT_PLATFORMS = ["douyin", "xiaohongshu", "bilibili", "kuaishou"] as const

function SentimentPlatformChoices({ selected, onChange, disabled }: {
  selected: string[]
  onChange: (selected: string[]) => void
  disabled?: boolean
}) {
  const summary =
    selected.length === 0
      ? "请选择平台"
      : selected.length === SELECTABLE_SENTIMENT_PLATFORMS.length
        ? "全部 4 平台"
        : selected.map((p) => PLATFORM_NAMES[p] || p).join("+")

  const toggle = (platform: string) => {
    if (selected.includes(platform)) {
      onChange(selected.filter((v) => v !== platform))
    } else {
      onChange([...selected, platform])
    }
  }

  return (
    <div>
      <Label className="mb-1.5 block text-xs text-muted-foreground">目标平台（可多选）</Label>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="outline"
            disabled={disabled}
            className="h-10 w-full justify-between rounded-md border border-border bg-black px-3 text-sm font-normal text-foreground hover:bg-accent/50"
          >
            <span className="truncate">{summary}</span>
            <ChevronDown className="ml-2 h-4 w-4 shrink-0 opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-56 border border-border bg-black p-1 text-foreground">
          <DropdownMenuItem
            className="cursor-pointer px-2.5 py-2 text-xs focus:bg-accent"
            onSelect={(e) => {
              e.preventDefault()
              onChange(["douyin", "xiaohongshu"])
            }}
          >
            主流默认（抖音 + 小红书）
          </DropdownMenuItem>
          <DropdownMenuItem
            className="cursor-pointer px-2.5 py-2 text-xs focus:bg-accent"
            onSelect={(e) => {
              e.preventDefault()
              onChange([...SELECTABLE_SENTIMENT_PLATFORMS])
            }}
          >
            全选 4 平台（抖 / 红 / B / 快）
          </DropdownMenuItem>
          <DropdownMenuSeparator className="bg-border" />
          {SELECTABLE_SENTIMENT_PLATFORMS.map((platform) => {
            const isChecked = selected.includes(platform)
            return (
              <DropdownMenuItem
                key={platform}
                onSelect={(e) => {
                  e.preventDefault()
                  toggle(platform)
                }}
                className="flex cursor-pointer items-center gap-2.5 px-2.5 py-2 text-xs focus:bg-accent"
              >
                <span
                  className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                    isChecked ? "border-primary bg-primary text-primary-foreground" : "border-border bg-transparent"
                  }`}
                >
                  {isChecked ? <Check className="h-3 w-3" /> : null}
                </span>
                <span>{PLATFORM_NAMES[platform]}</span>
              </DropdownMenuItem>
            )
          })}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}

type SentimentComment = {
  id: number
  comment_id: string
  author_name: string
  content: string
  likes: number
  reply_count: number
  ip_location: string
  publish_time: string | null
  sentiment: "positive" | "neutral" | "negative"
  risk_level: "high" | "medium" | "low"
  matched_risk_words: string[]
  crawl_source: string
}

const SENTIMENT_BADGE: Record<string, { label: string; cls: string }> = {
  negative: { label: "负面", cls: "border-red-500/40 bg-red-500/15 text-red-400" },
  neutral: { label: "中性", cls: "border-zinc-500/40 bg-zinc-500/15 text-zinc-300" },
  positive: { label: "正面", cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-400" },
}

const RISK_BADGE: Record<string, { label: string; cls: string }> = {
  high: { label: "高风险", cls: "border-red-500/50 bg-red-500/20 text-red-300" },
  medium: { label: "中风险", cls: "border-amber-500/50 bg-amber-500/15 text-amber-300" },
  low: { label: "正常", cls: "border-border bg-muted/40 text-muted-foreground" },
}

function fmtNum(n: number): string {
  if (n >= 10000) return `${(n / 10000).toFixed(1)}w`
  return n.toLocaleString()
}

function SentimentControlPageInner() {
  const { toast } = useToast()

  const [topics, setTopics] = useState<SentimentTopic[]>([])
  const [watchBusy, setWatchBusy] = useState<number | null>(null)
  const [selectedTopicId, setSelectedTopicId] = useState<string>("all")
  const [days, setDays] = useState<number>(30)
  const [overview, setOverview] = useState<SentimentOverview | null>(null)

  const [items, setItems] = useState<SentimentItem[]>([])
  const [totalItems, setTotalItems] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [platformFilter, setPlatformFilter] = useState("all")
  const [sentimentFilter, setSentimentFilter] = useState("all")
  const [statusFilter, setStatusFilter] = useState("all")
  const [riskFilter, setRiskFilter] = useState("all")
  const [trashPending, setTrashPending] = useState(false)
  const [hideAds, setHideAds] = useState(true)
  const [clearingItems, setClearingItems] = useState(false)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [batchDeleting, setBatchDeleting] = useState(false)
  const [searchInput, setSearchInput] = useState("")
  const [loading, setLoading] = useState(true)

  const [crawlReceipt, setCrawlReceipt] = useState<string[]>([])
  const [crawlJob, setCrawlJob] = useState<string | null>(null)
  const [crawlStopping, setCrawlStopping] = useState(false)
  const [itemSort, setItemSort] = useState("risk")

  // 快速抓取栏
  const [quickKeyword, setQuickKeyword] = useState("")
  const [quickPlatforms, setQuickPlatforms] = useState<string[]>(["douyin", "xiaohongshu"])
  const [sourceMode, setSourceMode] = useState("browser_first")
  const [crawlQuantity, setCrawlQuantity] = useState("")
  const [crawling, setCrawling] = useState(false)

  // 新建主题表单
  const [showNewTopic, setShowNewTopic] = useState(false)
  const [topicName, setTopicName] = useState("")
  const [topicKeywords, setTopicKeywords] = useState("")
  const [topicPlatforms, setTopicPlatforms] = useState<string[]>([])
  const [topicNegWords, setTopicNegWords] = useState("")
  const [creatingTopic, setCreatingTopic] = useState(false)

  // 评论区深挖抽屉
  const [commentTarget, setCommentTarget] = useState<SentimentItem | null>(null)
  const [comments, setComments] = useState<SentimentComment[]>([])
  const [commentSummary, setCommentSummary] = useState({ total: 0, negative: 0, neutral: 0, positive: 0 })
  const [commentSentimentFilter, setCommentSentimentFilter] = useState("all")
  const [commentsLoading, setCommentsLoading] = useState(false)
  const [commentsCrawling, setCommentsCrawling] = useState(false)

  const loadComments = useCallback(async (itemId: number, sent = "all") => {
    setCommentsLoading(true)
    try {
      const sParam = sent !== "all" ? `&sentiment=${sent}` : ""
      const res = await fetch(`/api/v1/sentiment/items/${itemId}/comments?page=1&page_size=50${sParam}`, {
        cache: "no-store",
      })
      const payload = await res.json().catch(() => null)
      if (payload?.data) {
        setComments(payload.data.items || [])
        setCommentSummary(payload.data.summary || { total: 0, negative: 0, neutral: 0, positive: 0 })
      }
    } finally {
      setCommentsLoading(false)
    }
  }, [])

  const openCommentDrawer = (item: SentimentItem) => {
    setCommentTarget(item)
    setCommentSentimentFilter("all")
    void loadComments(item.id, "all")
  }

  const handleCrawlComments = async () => {
    if (!commentTarget) return
    setCommentsCrawling(true)
    try {
      const res = await fetch(`/api/v1/sentiment/items/${commentTarget.id}/comments/crawl?max_comments=40`, {
        method: "POST",
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(payload?.error || "评论区深挖失败")
      }
      toast({
        title: `已深挖 ${payload.data?.saved ?? 0} 条评论`,
        description: "已自动完成情绪与风险词分析",
      })
      await loadComments(commentTarget.id, commentSentimentFilter)
    } catch (err) {
      toast({
        title: "评论区深挖失败",
        description: err instanceof Error ? err.message : String(err),
        variant: "destructive",
      })
    } finally {
      setCommentsCrawling(false)
    }
  }

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const topicParam = selectedTopicId !== "all" ? `&topic_id=${selectedTopicId}` : ""
      const platParam = platformFilter !== "all" ? `&platform=${platformFilter}` : ""
      const sentParam = sentimentFilter !== "all" ? `&sentiment=${sentimentFilter}` : ""
      const statParam = statusFilter !== "all" ? `&status=${statusFilter}` : ""
      const riskParam = riskFilter !== "all" ? `&risk_level=${riskFilter}` : ""
      const kwParam = searchInput.trim() ? `&keyword=${encodeURIComponent(searchInput.trim())}` : ""
      const adParam = hideAds ? "&hide_ads=true" : ""

      const [tRes, oRes, iRes] = await Promise.all([
        fetch("/api/v1/sentiment/topics", { cache: "no-store" }),
        fetch(`/api/v1/sentiment/overview?days=${days}${topicParam}${platParam}`, { cache: "no-store" }),
        fetch(
          `/api/v1/sentiment/items?page=${page}&page_size=${pageSize}&sort=${itemSort}${topicParam}${platParam}${sentParam}${statParam}${riskParam}${kwParam}${adParam}`,
          { cache: "no-store" }
        ),
      ])

      const [tJson, oJson, iJson] = await Promise.all([
        tRes.json().catch(() => null),
        oRes.json().catch(() => null),
        iRes.json().catch(() => null),
      ])

      if (tJson?.data?.items) setTopics(tJson.data.items)
      if (oJson?.data) setOverview(oJson.data)
      if (iJson?.data) {
        const nextItems: SentimentItem[] = iJson.data.items || []
        const visibleSet = new Set(nextItems.map((item) => item.id))
        setItems(nextItems)
        setTotalItems(iJson.data.total || 0)
        setSelectedIds((prev) => prev.filter((id) => visibleSet.has(id)))
      }
    } finally {
      setLoading(false)
    }
  }, [days, hideAds, itemSort, page, pageSize, platformFilter, riskFilter, searchInput, selectedTopicId, sentimentFilter, statusFilter])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const hasActiveWatch = topics.some((topic) => topic.watch_enabled)
  useEffect(() => {
    if (!hasActiveWatch || crawlJob) return
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void loadAll()
    }, 30_000)
    return () => clearInterval(timer)
  }, [crawlJob, hasActiveWatch, loadAll])

  useEffect(() => {
    const pending = sessionStorage.getItem("prism.sentiment.crawl")
    if (pending) {
      setCrawling(true)
      setCrawlJob(pending)
    }
  }, [])

  useEffect(() => {
    if (!crawlJob) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    let batches = 0
    const controller = new AbortController()
    const finish = () => {
      sessionStorage.removeItem("prism.sentiment.crawl")
      setCrawlJob(null)
      setCrawling(false)
      setCrawlStopping(false)
    }

    const poll = async () => {
      try {
        const res = await fetch(`/api/v1/sentiment/crawl/jobs/${crawlJob}`, {
          cache: "no-store", signal: controller.signal,
        })
        if (cancelled) return
        const payload = await res.json().catch(() => null)
        if (cancelled) return
        if (res.status === 404) {
          setCrawlReceipt(["后台任务已失效（服务可能重启），此前已入库的批次仍保留。"])
          finish()
          void loadAll()
          return
        }
        if (!res.ok || !payload?.success) throw new Error("暂未连接后台任务")
        const result = payload.data
        const stateNames: Record<string, string> = {
          queued: "排队中", running: "后台抓取中", stopping: "正在停止",
          done: "抓取结束", partial: "部分通道失败", cancelled: "已停止", failed: "抓取失败",
        }
        const runNames: Record<string, string> = { queued: "排队", running: "进行中", done: "结束", failed: "失败", cancelled: "已停止" }
        const sources: Record<string, string> = { browser: "平台直采", tikhub_backup: "TikHub 备用", none: "暂未取得" }
        const label = stateNames[result.status] || result.status
        const quantity = result.max_items_per_pair == null ? "不限条数" : `每关键词、每平台最多 ${result.max_items_per_pair} 条`
        const summary = `${label} · ${quantity} · 已入库 ${result.batches} 批，新增 ${result.inserted} 条，更新 ${result.updated} 条`
        const runs = result.runs as Array<{
          keyword: string; platform: string; status: string; count: number; rounds: number
          source: string; error?: string; stop_reason?: string
        }>
        setCrawlReceipt([summary, ...runs.map((r) =>
          `${r.keyword} · ${PLATFORM_NAMES[r.platform] || r.platform}：${r.count} 条 / ${r.rounds} 轮（${runNames[r.status]}，${sources[r.source] || r.source}）${[r.error, r.stop_reason].filter(Boolean).map((reason) => ` — ${reason}`).join("")}`
        )])
        if (result.batches !== batches) {
          batches = result.batches
          void loadAll()
        }
        if (["done", "partial", "failed", "cancelled"].includes(result.status)) {
          finish()
          toast({ title: summary, variant: result.status === "failed" ? "destructive" : "default" })
          return
        }
        timer = setTimeout(() => void poll(), 2000)
      } catch {
        if (!cancelled) timer = setTimeout(() => void poll(), 4000)
      }
    }
    void poll()
    return () => {
      cancelled = true
      controller.abort()
      clearTimeout(timer)
    }
  }, [crawlJob, loadAll, toast])

  const handleQuickCrawl = async (topicId?: number) => {
    const kw = quickKeyword.trim()
    if (crawling) return
    if (!topicId && !kw) {
      toast({ title: "请输入监控关键词", variant: "destructive" })
      return
    }
    if (!topicId && quickPlatforms.length === 0) {
      toast({ title: "请至少勾选一个平台", variant: "destructive" })
      return
    }
    const rawQuantity = crawlQuantity.trim()
    const quantity = rawQuantity ? Number(rawQuantity) : null
    if (quantity !== null && (!/^\d+$/.test(rawQuantity) || !Number.isSafeInteger(quantity) || quantity < 1)) {
      toast({ title: "抓取条数请输入正整数，或留空表示不限", variant: "destructive" })
      return
    }
    setCrawlReceipt([])
    setCrawling(true)
    try {
      const res = await fetch("/api/v1/sentiment/crawl/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic_id: topicId ?? null,
          keyword: topicId ? null : kw,
          platforms: topicId ? null : quickPlatforms,
          source_mode: sourceMode,
          max_items_per_pair: quantity,
        }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) throw new Error(payload?.error || "无法启动后台抓取")
      sessionStorage.setItem("prism.sentiment.crawl", payload.data.id)
      setCrawlJob(payload.data.id)
      setPage(1)
    } catch (err) {
      setCrawling(false)
      toast({ title: "抓取失败", description: err instanceof Error ? err.message : String(err), variant: "destructive" })
    }
  }

  const handleCancelCrawl = async () => {
    if (!crawlJob || crawlStopping) return
    setCrawlStopping(true)
    try {
      const res = await fetch(`/api/v1/sentiment/crawl/jobs/${crawlJob}/cancel`, { method: "POST" })
      if (!res.ok) throw new Error("未能停止后台任务")
    } catch (err) {
      setCrawlStopping(false)
      toast({ title: "停止失败", description: err instanceof Error ? err.message : String(err), variant: "destructive" })
    }
  }

  const handleCreateTopic = async () => {
    const keywords = topicKeywords
      .replace(/，/g, ",")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
    const negativeWords = topicNegWords
      .replace(/，/g, ",")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
    if (!topicName.trim() || keywords.length === 0) {
      toast({ title: "请填写主题名称和至少一个关键词", variant: "destructive" })
      return
    }
    if (topicPlatforms.length === 0) {
      toast({ title: "请至少勾选一个平台", variant: "destructive" })
      return
    }
    setCreatingTopic(true)
    try {
      const res = await fetch("/api/v1/sentiment/topics", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: topicName.trim(),
          keywords,
          negative_words: negativeWords,
          platforms: topicPlatforms,
          source_mode: sourceMode,
        }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(payload?.error || "创建主题失败")
      }
      toast({ title: "监控主题已创建" })
      setShowNewTopic(false)
      setTopicName("")
      setTopicKeywords("")
      setTopicPlatforms([])
      setTopicNegWords("")
      await loadAll()
    } catch (err) {
      toast({
        title: "创建失败",
        description: err instanceof Error ? err.message : String(err),
        variant: "destructive",
      })
    } finally {
      setCreatingTopic(false)
    }
  }

  const handleDeleteTopic = async (id: number) => {
    const res = await fetch(`/api/v1/sentiment/topics/${id}`, { method: "DELETE" })
    if (res.ok) {
      if (selectedTopicId === String(id)) setSelectedTopicId("all")
      toast({ title: "主题已删除" })
      await loadAll()
    }
  }

  const handleToggleWatch = async (topic: SentimentTopic) => {
    if (watchBusy !== null) return
    const enabled = !topic.watch_enabled
    setWatchBusy(topic.id)
    try {
      const response = await fetch(`/api/v1/sentiment/topics/${topic.id}/watch`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled, interval_seconds: topic.watch_interval || 300 }),
      })
      const result = await response.json().catch(() => null)
      if (!response.ok || !result?.success) throw new Error(result?.error || "巡检状态未更新")
      setTopics((previous) => previous.map((item) => item.id === topic.id ? result.data : item))
      toast({ title: enabled ? "已开启连续巡检，仅用平台直采" : "已暂停连续巡检" })
    } catch (err) {
      toast({ title: "设置巡检失败", description: err instanceof Error ? err.message : String(err), variant: "destructive" })
    } finally {
      setWatchBusy(null)
    }
  }

  const handleUpdateItem = async (id: number, patch: { status?: string; sentiment?: string }) => {
    const res = await fetch(`/api/v1/sentiment/items/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    })
    if (res.ok) {
      await loadAll()
    }
  }

  const handleTrashItem = async (item: SentimentItem, restore: boolean) => {
    if (trashPending || (!restore && !window.confirm("移到舆情回收站？不会删除原帖或评论，可随时恢复。"))) return
    setTrashPending(true)
    try {
      const res = await fetch(`/api/v1/sentiment/items/${item.id}${restore ? "/restore" : ""}`, {
        method: restore ? "POST" : "DELETE",
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) throw new Error(payload?.error || "操作没有完成，请刷新后重试")
      toast({ title: restore ? "已恢复舆情记录" : "已移到舆情回收站" })
      if (page > 1 && items.length === 1) setPage(page - 1)
      else await loadAll()
    } catch (err) {
      toast({ title: restore ? "恢复失败" : "删除失败", description: err instanceof Error ? err.message : String(err), variant: "destructive" })
    } finally {
      setTrashPending(false)
    }
  }

  const toggleSelectId = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]))
  }

  const allVisibleSelected = items.length > 0 && items.every((it) => selectedIds.includes(it.id))

  const toggleSelectAllVisible = () => {
    if (allVisibleSelected) {
      const visibleSet = new Set(items.map((it) => it.id))
      setSelectedIds((prev) => prev.filter((id) => !visibleSet.has(id)))
    } else {
      setSelectedIds(Array.from(new Set([...selectedIds, ...items.map((it) => it.id)])))
    }
  }

  const handleBatchDeleteSelected = async () => {
    if (selectedIds.length === 0 || batchDeleting) return
    if (!window.confirm(`确定永久删除已选的 ${selectedIds.length} 条舆情记录及关联评论吗？此操作不可撤销。`)) return
    setBatchDeleting(true)
    try {
      const res = await fetch("/api/v1/sentiment/items/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: selectedIds }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) throw new Error(payload?.error || "批量删除失败")
      toast({
        title: `已永久删除 ${payload.data?.deleted ?? 0} 条舆情记录`,
        description: payload.data?.comments_deleted ? `同步清理 ${payload.data.comments_deleted} 条关联评论` : undefined,
      })
      setSelectedIds([])
      if (page > 1 && selectedIds.length >= items.length) setPage(page - 1)
      else await loadAll()
    } catch (err) {
      toast({
        title: "批量删除失败",
        description: err instanceof Error ? err.message : String(err),
        variant: "destructive",
      })
    } finally {
      setBatchDeleting(false)
    }
  }

  const hasActiveFilter =
    selectedTopicId !== "all" ||
    platformFilter !== "all" ||
    sentimentFilter !== "all" ||
    statusFilter !== "all" ||
    riskFilter !== "all" ||
    searchInput.trim() !== ""

  const handleDeleteFiltered = async () => {
    if (clearingItems || totalItems === 0) return
    const scopeDesc = hasActiveFilter ? "当前筛选范围的" : "全部"
    if (!window.confirm(`确定永久删除${scopeDesc}舆情数据及关联评论吗？此操作不可撤销。`)) return
    setClearingItems(true)
    try {
      const params = new URLSearchParams()
      if (selectedTopicId !== "all") params.set("topic_id", selectedTopicId)
      if (platformFilter !== "all") params.set("platform", platformFilter)
      if (sentimentFilter !== "all") params.set("sentiment", sentimentFilter)
      if (statusFilter !== "all") params.set("status", statusFilter)
      if (riskFilter !== "all") params.set("risk_level", riskFilter)
      if (searchInput.trim()) params.set("keyword", searchInput.trim())
      const res = await fetch(`/api/v1/sentiment/items?${params.toString()}`, { method: "DELETE" })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) throw new Error(payload?.error || "清空失败")
      toast({ title: `已删除 ${payload.data?.deleted ?? 0} 条舆情数据` })
      setSelectedIds([])
      setPage(1)
      await loadAll()
    } catch (err) {
      toast({
        title: "删除失败",
        description: err instanceof Error ? err.message : String(err),
        variant: "destructive",
      })
    } finally {
      setClearingItems(false)
    }
  }

  const handleExportCsv = () => {
    const params = new URLSearchParams({ sort: itemSort })
    if (selectedTopicId !== "all") params.set("topic_id", selectedTopicId)
    if (platformFilter !== "all") params.set("platform", platformFilter)
    if (sentimentFilter !== "all") params.set("sentiment", sentimentFilter)
    if (statusFilter !== "all") params.set("status", statusFilter)
    if (riskFilter !== "all") params.set("risk_level", riskFilter)
    if (searchInput.trim()) params.set("keyword", searchInput.trim())
    window.open(`/api/v1/sentiment/export?${params.toString()}`, "_blank")
  }

  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize))
  const summary = overview?.summary
  const readiness = overview?.readiness

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <PageHeader
        title="舆情数据"
        icon={<ShieldAlert className="h-5 w-5" />}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {readiness && (
              <div className="hidden items-center gap-1.5 md:flex">
                <Badge variant={readiness.douyin_browser_ready ? "default" : "secondary"} className="text-xs">
                  抖音登录态：{readiness.douyin_browser_ready ? "就绪" : "未登录"}
                </Badge>
                <Badge variant={readiness.xiaohongshu_browser_ready ? "default" : "secondary"} className="text-xs">
                  小红书登录态：{readiness.xiaohongshu_browser_ready ? "就绪" : "未登录"}
                </Badge>
                <Badge variant={readiness.tikhub_backup_ready ? "outline" : "secondary"} className="text-xs">
                  TikHub 备用：{readiness.tikhub_backup_ready ? "可用" : "未配置"}
                </Badge>
              </div>
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="sm" variant="outline">
                  <Download className="mr-1.5 h-3.5 w-3.5" />
                  导出明细
                  <ChevronDown className="ml-1.5 h-3.5 w-3.5 opacity-60" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-48">
                <DropdownMenuItem className="cursor-pointer text-xs" onClick={handleExportCsv}>
                  导出舆情明细 (.csv)
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  className="cursor-pointer text-xs"
                  onClick={async () => {
                    try {
                      const res = await fetch("/api/v1/sentiment/feishu-export", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                          target: "bitable",
                          topic_id: selectedTopicId !== "all" ? Number(selectedTopicId) : null,
                          platform: platformFilter !== "all" ? platformFilter : null,
                          sentiment: sentimentFilter !== "all" ? sentimentFilter : null,
                          hide_ads: hideAds,
                        }),
                      })
                      const json = await res.json().catch(() => null)
                      if (!res.ok || !json?.success) throw new Error(json?.error || "同步失败")
                      toast({ title: "已同步到飞书多维表格", description: `共写入 ${json.data?.rows ?? 0} 条舆情` })
                      if (json.data?.url) window.open(json.data.url, "_blank")
                    } catch (err) {
                      toast({ variant: "destructive", title: "飞书多维表格同步失败", description: String(err) })
                    }
                  }}
                >
                  同步到飞书多维表格
                </DropdownMenuItem>
                <DropdownMenuItem
                  className="cursor-pointer text-xs"
                  onClick={async () => {
                    try {
                      const res = await fetch("/api/v1/sentiment/feishu-export", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                          target: "sheet",
                          topic_id: selectedTopicId !== "all" ? Number(selectedTopicId) : null,
                          platform: platformFilter !== "all" ? platformFilter : null,
                          sentiment: sentimentFilter !== "all" ? sentimentFilter : null,
                          hide_ads: hideAds,
                        }),
                      })
                      const json = await res.json().catch(() => null)
                      if (!res.ok || !json?.success) throw new Error(json?.error || "导出失败")
                      toast({ title: "已导出为飞书电子表格", description: `共写入 ${json.data?.rows ?? 0} 条舆情` })
                      if (json.data?.url) window.open(json.data.url, "_blank")
                    } catch (err) {
                      toast({ variant: "destructive", title: "飞书电子表格导出失败", description: String(err) })
                    }
                  }}
                >
                  导出为飞书电子表格
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <Button size="sm" variant="outline" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新
            </Button>
          </div>
        }
      />

      {/* 即时关键词抓取栏 */}
      <div className="rounded-xl border border-border bg-card/60 p-4">
        <div className="grid items-end gap-3 md:grid-cols-12">
          <div className="md:col-span-3">
            <Label className="mb-1.5 block text-xs text-muted-foreground">即时抓取关键词（支持逗号分隔多词）</Label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
              <Input
                className="h-10 border-border bg-black pl-9"
                value={quickKeyword}
                onChange={(e) => setQuickKeyword(e.target.value)}
                placeholder="例如：品牌名、产品型号、竞品词、避雷"
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleQuickCrawl()
                }}
              />
            </div>
          </div>
          <div className="md:col-span-2">
            <SentimentPlatformChoices selected={quickPlatforms} onChange={setQuickPlatforms} disabled={crawling} />
          </div>
          <div className="md:col-span-3">
            <Label className="mb-1.5 block text-xs text-muted-foreground">采集通道</Label>
            <Select value={sourceMode} onValueChange={setSourceMode}>
              <SelectTrigger className="h-10 border-border bg-black">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="browser_first">优先登录账号采集</SelectItem>
                <SelectItem value="browser_only">仅登录账号采集</SelectItem>
                <SelectItem value="tikhub_backup">仅公开接口备用</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="md:col-span-2">
            <Label htmlFor="sentiment-crawl-quantity" className="mb-1.5 block text-xs text-muted-foreground">每词每平台抓取条数</Label>
            <Input
              id="sentiment-crawl-quantity"
              className="h-10 border-border bg-black"
              inputMode="numeric"
              placeholder="留空不限"
              value={crawlQuantity}
              onChange={(event) => setCrawlQuantity(event.target.value)}
              disabled={crawling}
            />
          </div>
          <div className="flex items-end gap-2 md:col-span-2">
            <Button className="h-10 flex-1" onClick={() => void handleQuickCrawl()} disabled={crawling || quickPlatforms.length === 0}>
              {crawling ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Play className="mr-1.5 h-4 w-4" />}
              立即抓取
            </Button>
          </div>
        </div>
      </div>

      {crawlReceipt.length > 0 && (
        <section aria-label="抓取回执" role="status" className="space-y-1 rounded-xl border border-border p-3 text-xs">
          {crawlReceipt.map((line, i) => <p key={i}>{line}</p>)}
          {crawlJob && (
            <Button size="sm" variant="outline" disabled={crawlStopping} onClick={() => void handleCancelCrawl()}>
              {crawlStopping ? "正在停止…" : "停止后台抓取"}
            </Button>
          )}
        </section>
      )}

      <SentimentUtilities onKeyword={(word) => {
        const list = quickKeyword.split(/[,，]/).map((value) => value.trim()).filter(Boolean)
        if (list.includes(word)) return "该关键词已经加入"
        if (list.length >= 5) return "当前任务最多 5 个关键词；先移除一个关键词再添加"
        setQuickKeyword([...list, word].join("，"))
        return `已加入待抓关键词：${word}`
      }} />

      {/* 监控主题管理 */}
      <div className="space-y-3 rounded-xl border border-border bg-card/60 p-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-foreground">监控主题</h2>
            <span className="text-xs text-muted-foreground">开启后持续后台巡检，上一轮结束后默认 5 分钟再抓，只走平台直采</span>
          </div>
          <Button size="sm" variant="outline" onClick={() => { setTopicPlatforms([]); setShowNewTopic((v) => !v) }}>
            <Plus className="mr-1.5 h-3.5 w-3.5" />
            新建主题
          </Button>
        </div>

        {showNewTopic && (
          <div className="grid gap-3 rounded-lg border border-border bg-background/60 p-3 md:grid-cols-4">
            <div className="space-y-1">
              <Label className="text-xs">主题名称</Label>
              <Input value={topicName} onChange={(e) => setTopicName(e.target.value)} placeholder="如：主力产品口碑监控" />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">监控关键词（逗号分隔）</Label>
              <Input value={topicKeywords} onChange={(e) => setTopicKeywords(e.target.value)} placeholder="品牌A, 型号X" />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">自定义风险词（可选）</Label>
              <Input value={topicNegWords} onChange={(e) => setTopicNegWords(e.target.value)} placeholder="漏水, 异响, 售后差" />
            </div>
            <SentimentPlatformChoices selected={topicPlatforms} onChange={setTopicPlatforms} disabled={creatingTopic} />
            <div className="flex items-end gap-2 md:col-span-4">
              <Button size="sm" onClick={() => void handleCreateTopic()} disabled={creatingTopic || topicPlatforms.length === 0}>
                {creatingTopic && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
                保存主题
              </Button>
              <Button size="sm" variant="ghost" onClick={() => { setShowNewTopic(false); setTopicPlatforms([]) }}>
                取消
              </Button>
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant={selectedTopicId === "all" ? "default" : "outline"}
            onClick={() => {
              setSelectedTopicId("all")
              setPage(1)
            }}
          >
            全部舆情
          </Button>
          {topics.map((t) => (
            <div
              key={t.id}
              className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs ${
                selectedTopicId === String(t.id)
                  ? "border-primary bg-primary/10 text-foreground"
                  : "border-border bg-background/40 text-muted-foreground"
              }`}
            >
              <button
                type="button"
                className="font-medium hover:text-foreground"
                onClick={() => {
                  setSelectedTopicId(String(t.id))
                  setPage(1)
                }}
              >
                {t.name}（{t.item_count}
                {t.negative_count > 0 ? ` / 负${t.negative_count}` : ""}）
              </button>
              <button
                type="button"
                aria-pressed={!!t.watch_enabled}
                disabled={watchBusy !== null}
                className="rounded border border-border px-1.5 py-0.5 hover:bg-accent"
                onClick={() => void handleToggleWatch(t)}
              >
                {t.watch_enabled ? (t.watch_last_status === "running" ? "巡检中 · 暂停" : "持续监控 · 暂停") : "开启持续监控"}
              </button>
              <button
                type="button"
                title="抓取该主题"
                className="rounded p-0.5 hover:bg-accent hover:text-foreground"
                onClick={() => void handleQuickCrawl(t.id)}
                disabled={crawling}
              >
                <Play className="h-3 w-3" />
              </button>
              <button
                type="button"
                title="删除主题"
                className="rounded p-0.5 hover:bg-destructive/20 hover:text-destructive"
                onClick={() => void handleDeleteTopic(t.id)}
              >
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* KPI 卡片 */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-border bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>监控声量总数</span>
            <Sparkles className="h-4 w-4 text-sky-400" />
          </div>
          <div className="mt-2 text-2xl font-bold text-foreground">{fmtNum(summary?.total ?? 0)}</div>
          <div className="mt-1 text-xs text-muted-foreground">近 {days} 天实际入库的去重帖数，不是平台全量</div>
        </div>

        <div className="rounded-xl border border-border bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>负面 / 风险告警</span>
            <MessageSquareWarning className="h-4 w-4 text-red-400" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-red-400">{fmtNum(summary?.negative ?? 0)}</span>
            <span className="text-xs text-red-300">高风险 {summary?.high_risk ?? 0}</span>
          </div>
          <div className="mt-1 text-xs text-muted-foreground">
            负面占比 {summary && summary.total > 0 ? `${((summary.negative / summary.total) * 100).toFixed(1)}%` : "0%"}
          </div>
        </div>

        <div className="rounded-xl border border-border bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>正面口碑声量</span>
            <CheckCircle2 className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="mt-2 text-2xl font-bold text-emerald-400">{fmtNum(summary?.positive ?? 0)}</div>
          <div className="mt-1 text-xs text-muted-foreground">中性 {fmtNum(summary?.neutral ?? 0)} 条</div>
        </div>

        <div className="rounded-xl border border-border bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>总互动传播热度</span>
            <AlertTriangle className="h-4 w-4 text-amber-400" />
          </div>
          <div className="mt-2 text-2xl font-bold text-foreground">{fmtNum(summary?.total_engagement ?? 0)}</div>
          <div className="mt-1 text-xs text-muted-foreground">点赞 + 评论 + 收藏 + 转发</div>
        </div>
      </div>

      {/* 声量与情感分布直方图 */}
      <div className="rounded-xl border border-border bg-card/60 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-foreground">声量与情感分布直方图</h2>
            <p className="text-xs text-muted-foreground">按日统计正面、中性、负面舆情走势</p>
          </div>
          <div className="flex items-center gap-1.5">
            {[
              { v: 7, label: "7天" },
              { v: 30, label: "30天" },
              { v: 90, label: "90天" },
              { v: 180, label: "半年" },
            ].map((opt) => (
              <Button
                key={opt.v}
                size="sm"
                variant={days === opt.v ? "default" : "outline"}
                className="h-7 px-2.5 text-xs"
                onClick={() => setDays(opt.v)}
              >
                {opt.label}
              </Button>
            ))}
          </div>
        </div>

        {overview?.daily && overview.daily.length > 0 ? (
          <div className="h-[260px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={overview.daily} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.08)" />
                <XAxis dataKey="day" tick={{ fontSize: 11, fill: "#a1a1aa" }} />
                <YAxis tick={{ fontSize: 11, fill: "#a1a1aa" }} allowDecimals={false} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#18181b",
                    borderColor: "rgba(255,255,255,0.12)",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="negative" name="负面" stackId="a" fill="#ef4444" radius={[0, 0, 0, 0]} />
                <Bar dataKey="neutral" name="中性" stackId="a" fill="#71717a" radius={[0, 0, 0, 0]} />
                <Bar dataKey="positive" name="正面" stackId="a" fill="#10b981" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="flex h-[180px] items-center justify-center text-xs text-muted-foreground">
            暂无舆情趋势数据，请在上方输入关键词点击「立即抓取」
          </div>
        )}
      </div>

      {/* 明细数据表 + 分页 */}
      <div className="space-y-3 rounded-xl border border-border bg-card/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold text-foreground">舆情明细表（共 {totalItems} 条）</h2>
            <Button
              size="sm"
              variant={hideAds ? "default" : "outline"}
              className="h-7 px-2.5 text-xs"
              onClick={() => {
                setHideAds((v) => !v)
                setPage(1)
              }}
            >
              {hideAds ? "已过滤广子/营销号" : "过滤广子"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2.5 text-xs text-muted-foreground hover:text-destructive"
              disabled={clearingItems || totalItems === 0}
              onClick={() => void handleDeleteFiltered()}
            >
              <Trash2 className="mr-1 h-3 w-3" />
              {hasActiveFilter ? `清空筛选结果 (${totalItems})` : "清空数据"}
            </Button>
            {selectedIds.length > 0 && (
              <>
                <Button
                  size="sm"
                  variant="destructive"
                  className="h-7 px-2.5 text-xs"
                  disabled={batchDeleting}
                  onClick={() => void handleBatchDeleteSelected()}
                >
                  {batchDeleting ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Trash2 className="mr-1 h-3 w-3" />}
                  删除已选 ({selectedIds.length})
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2 text-xs"
                  onClick={() => setSelectedIds([])}
                >
                  取消选择
                </Button>
              </>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              className="h-8 w-44 text-xs"
              placeholder="筛选标题 / 作者 / 关键词"
              value={searchInput}
              onChange={(e) => {
                setSearchInput(e.target.value)
                setPage(1)
              }}
            />
            <Select
              value={platformFilter}
              onValueChange={(v) => {
                setPlatformFilter(v)
                setPage(1)
              }}
            >
              <SelectTrigger className="h-8 w-28 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部平台</SelectItem>
                <SelectItem value="douyin">抖音</SelectItem>
                <SelectItem value="xiaohongshu">小红书</SelectItem>
                <SelectItem value="bilibili">B站</SelectItem>
                <SelectItem value="kuaishou">快手</SelectItem>
              </SelectContent>
            </Select>
            <Select
              value={sentimentFilter}
              onValueChange={(v) => {
                setSentimentFilter(v)
                setPage(1)
              }}
            >
              <SelectTrigger className="h-8 w-28 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部情感</SelectItem>
                <SelectItem value="negative">仅负面</SelectItem>
                <SelectItem value="neutral">仅中性</SelectItem>
                <SelectItem value="positive">仅正面</SelectItem>
              </SelectContent>
            </Select>
            <Select
              value={riskFilter}
              onValueChange={(v) => {
                setRiskFilter(v)
                setPage(1)
              }}
            >
              <SelectTrigger aria-label="风险等级筛选" className="h-8 w-28 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部风险</SelectItem>
                <SelectItem value="high">高风险</SelectItem>
                <SelectItem value="medium">中风险</SelectItem>
                <SelectItem value="low">正常</SelectItem>
              </SelectContent>
            </Select>
            <Select
              value={statusFilter}
              onValueChange={(v) => {
                setStatusFilter(v)
                setPage(1)
              }}
            >
              <SelectTrigger className="h-8 w-28 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部状态</SelectItem>
                <SelectItem value="new">待处理</SelectItem>
                <SelectItem value="reviewed">已复核</SelectItem>
                <SelectItem value="ignored">已忽略</SelectItem>
                <SelectItem value="trashed">回收站</SelectItem>
              </SelectContent>
            </Select>
            <Select value={itemSort} onValueChange={(v) => { setItemSort(v); setPage(1) }}>
              <SelectTrigger aria-label="舆情明细排序" className="h-8 w-32 text-xs"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="risk">风险优先</SelectItem>
                <SelectItem value="published">发布时间</SelectItem>
                <SelectItem value="collected">采集时间</SelectItem>
                <SelectItem value="engagement">互动量最高</SelectItem>
                <SelectItem value="comments">评论数最多</SelectItem>
              </SelectContent>
            </Select>
            <Select
              value={String(pageSize)}
              onValueChange={(v) => {
                setPageSize(Number(v))
                setPage(1)
              }}
            >
              <SelectTrigger className="h-8 w-24 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="10">10条/页</SelectItem>
                <SelectItem value="20">20条/页</SelectItem>
                <SelectItem value="50">50条/页</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>

        <div className="overflow-x-auto rounded-lg border border-border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-10">
                  <input
                    type="checkbox"
                    aria-label="全选当前页舆情"
                    className="h-3.5 w-3.5 cursor-pointer rounded border-border accent-primary"
                    checked={allVisibleSelected}
                    onChange={toggleSelectAllVisible}
                  />
                </TableHead>
                <TableHead className="w-20">平台</TableHead>
                <TableHead className="w-28">关键词</TableHead>
                <TableHead>内容标题与作者</TableHead>
                <TableHead className="w-32">情感 / 风险</TableHead>
                <TableHead className="w-36">互动（赞/评/藏）</TableHead>
                <TableHead className="w-24">通道</TableHead>
                <TableHead className="w-32 text-right">处置</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={8} className="py-10 text-center text-xs text-muted-foreground">
                    {loading ? "加载中…" : "暂无匹配的舆情记录"}
                  </TableCell>
                </TableRow>
              ) : (
                items.map((it) => {
                  const sInfo = SENTIMENT_BADGE[it.sentiment] || SENTIMENT_BADGE.neutral
                  const rInfo = RISK_BADGE[it.risk_level] || RISK_BADGE.low
                  const isSelected = selectedIds.includes(it.id)
                  return (
                    <TableRow key={it.id} className={`${it.status === "ignored" ? "opacity-50" : ""} ${isSelected ? "bg-muted/40" : ""}`}>
                      <TableCell>
                        <input
                          type="checkbox"
                          aria-label={`选择舆情 ${it.id}`}
                          className="h-3.5 w-3.5 cursor-pointer rounded border-border accent-primary"
                          checked={isSelected}
                          onChange={() => toggleSelectId(it.id)}
                        />
                      </TableCell>
                      <TableCell className="text-xs font-medium">
                        {PLATFORM_NAMES[it.platform] || it.platform}
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        <div>{it.keyword}</div>
                        {it.matched_risk_words.length > 0 && (
                          <div className="mt-1 flex flex-wrap gap-1">
                            {it.matched_risk_words.slice(0, 3).map((w) => (
                              <span key={w} className="rounded bg-red-500/15 px-1 py-0.5 text-[10px] text-red-300">
                                {w}
                              </span>
                            ))}
                          </div>
                        )}
                      </TableCell>
                      <TableCell className="max-w-[360px]">
                        <div className="line-clamp-2 text-xs font-medium text-foreground">{it.title}</div>
                        <div className="mt-0.5 text-[11px] text-muted-foreground">
                          {it.author_name || "匿名"} · {it.publish_time || it.collected_at}
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          <span className={`rounded border px-1.5 py-0.5 text-[11px] ${sInfo.cls}`}>{sInfo.label}</span>
                          {it.risk_level !== "low" && (
                            <span className={`rounded border px-1.5 py-0.5 text-[11px] ${rInfo.cls}`}>{rInfo.label}</span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="font-mono text-xs text-muted-foreground">
                        {fmtNum(it.likes)} / {fmtNum(it.comments)} / {fmtNum(it.collects)}
                      </TableCell>
                      <TableCell className="text-[11px] text-muted-foreground">
                        {it.crawl_source === "browser" ? "登录态直采" : "TikHub备用"}
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="flex items-center justify-end gap-1">
                          {statusFilter === "trashed" ? (
                            <Button size="icon" variant="ghost" className="h-7 w-7" title="恢复舆情" aria-label="恢复舆情"
                              disabled={trashPending} onClick={() => void handleTrashItem(it, true)}>
                              <RotateCcw className="h-3.5 w-3.5" />
                            </Button>
                          ) : (<>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7"
                            title="评论区深挖"
                            onClick={() => openCommentDrawer(it)}
                          >
                            <MessageCircle className="h-3.5 w-3.5" />
                          </Button>
                          {it.url && (
                            <Button size="icon" variant="ghost" className="h-7 w-7" asChild title="打开原帖">
                              <a href={it.url} target="_blank" rel="noreferrer">
                                <ExternalLink className="h-3.5 w-3.5" />
                              </a>
                            </Button>
                          )}
                          <Button
                            size="icon"
                            variant={it.status === "reviewed" ? "default" : "ghost"}
                            className="h-7 w-7"
                            title="标记已复核"
                            onClick={() => void handleUpdateItem(it.id, { status: "reviewed" })}
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                          </Button>
                          <Button
                            size="icon"
                            variant={it.status === "ignored" ? "secondary" : "ghost"}
                            className="h-7 w-7"
                            title="忽略"
                            onClick={() => void handleUpdateItem(it.id, { status: "ignored" })}
                          >
                            <EyeOff className="h-3.5 w-3.5" />
                          </Button>
                          <Button size="icon" variant="ghost" className="h-7 w-7" title="移到舆情回收站" aria-label="移到舆情回收站"
                            disabled={trashPending} onClick={() => void handleTrashItem(it, false)}>
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                          </>)}
                        </div>
                      </TableCell>
                    </TableRow>
                  )
                })
              )}
            </TableBody>
          </Table>
        </div>

        {/* 分页控件 */}
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>
            第 {page} / {totalPages} 页 · 共 {totalItems} 条
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              上一页
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              下一页
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      </div>

      {/* 评论区批量深挖抽屉 */}
      <Sheet open={Boolean(commentTarget)} onOpenChange={(open) => { if (!open) setCommentTarget(null) }}>
        <SheetContent className="flex w-full flex-col sm:max-w-xl">
          <SheetHeader>
            <SheetTitle className="line-clamp-2 text-base">
              {commentTarget?.title || "评论区舆情深挖"}
            </SheetTitle>
            <SheetDescription>
              {commentTarget ? `${PLATFORM_NAMES[commentTarget.platform] || commentTarget.platform} · ${commentTarget.author_name || "匿名"}` : ""}
            </SheetDescription>
          </SheetHeader>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
            <div className="flex items-center gap-2 text-xs">
              <Badge variant="outline">共 {commentSummary.total} 条</Badge>
              <Badge className="border-red-500/40 bg-red-500/15 text-red-400">负面 {commentSummary.negative}</Badge>
              <Badge className="border-emerald-500/40 bg-emerald-500/15 text-emerald-400">正面 {commentSummary.positive}</Badge>
            </div>
            <div className="flex items-center gap-2">
              <Select
                value={commentSentimentFilter}
                onValueChange={(v) => {
                  setCommentSentimentFilter(v)
                  if (commentTarget) void loadComments(commentTarget.id, v)
                }}
              >
                <SelectTrigger className="h-7 w-24 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部</SelectItem>
                  <SelectItem value="negative">仅负面</SelectItem>
                  <SelectItem value="neutral">仅中性</SelectItem>
                  <SelectItem value="positive">仅正面</SelectItem>
                </SelectContent>
              </Select>
              <Button size="sm" className="h-7 text-xs" onClick={() => void handleCrawlComments()} disabled={commentsCrawling}>
                {commentsCrawling ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Play className="mr-1 h-3 w-3" />}
                深挖评论区
              </Button>
            </div>
          </div>

          <div className="mt-3 flex-1 space-y-2 overflow-y-auto pr-1">
            {commentsLoading ? (
              <div className="flex items-center justify-center py-12 text-xs text-muted-foreground">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                加载评论中…
              </div>
            ) : comments.length === 0 ? (
              <div className="py-12 text-center text-xs text-muted-foreground">
                暂无已入库评论，点击右上角「深挖评论区」立即抓取并分析情绪
              </div>
            ) : (
              comments.map((c) => {
                const sb = SENTIMENT_BADGE[c.sentiment] || SENTIMENT_BADGE.neutral
                return (
                  <div key={c.id} className="rounded-lg border border-border bg-card/50 p-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-foreground">
                        {c.author_name || "匿名用户"}
                        {c.ip_location ? <span className="ml-1.5 text-[11px] text-muted-foreground">· {c.ip_location}</span> : null}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] ${sb.cls}`}>{sb.label}</span>
                        <span className="font-mono text-[11px] text-muted-foreground">赞 {c.likes}</span>
                      </div>
                    </div>
                    <p className="mt-1.5 whitespace-pre-wrap text-foreground/90">{c.content}</p>
                    {c.matched_risk_words.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {c.matched_risk_words.map((w) => (
                          <span key={w} className="rounded bg-red-500/15 px-1.5 py-0.5 text-[10px] text-red-300">
                            {w}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  )
}

/**
 * 舆情数据中台默认隐藏（见 lib/module-visibility）。
 * 直接访问 /sentiment 时给一句明确提示，不渲染整页，也不发起任何采集请求。
 */
export default function SentimentControlPage() {
  if (isModuleVisible("sentiment")) return <SentimentControlPageInner />
  return (
    <div className="mx-auto flex max-w-[720px] flex-col items-center gap-3 px-5 py-24 text-center">
      <ShieldAlert className="h-8 w-8 text-foreground/40" />
      <h1 className="text-lg font-semibold text-foreground">舆情数据中台已隐藏</h1>
      <p className="text-sm text-muted-foreground">
        该模块当前不在界面中开放；已有数据仍保留在库里，需要恢复请在构建前设置
        <code className="mx-1 rounded bg-muted px-1 py-0.5 text-xs">NEXT_PUBLIC_SHOW_SENTIMENT=1</code>
        并重新构建前端。
      </p>
    </div>
  )
}
