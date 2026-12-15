"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import { useParams } from "next/navigation"
import {
  Activity,
  ArrowUpRight,
  ChevronDown,
  Cpu,
  Download,
  Gauge,
  Loader2,
  Play,
  RefreshCw,
  Users,
  Video as VideoIcon,
} from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { useToast } from "@/components/ui/use-toast"
import { cn } from "@/lib/utils"

import { CreatorDailyChart } from "../components/creator-daily-chart"
import { CreatorWorksPanel } from "../components/creator-works-panel"
import { OfficialBreadcrumb } from "../components/official-breadcrumb"
import {
  CREATOR_PLATFORM_ICONS,
  CreatorAccountItem,
  CreatorWorkItem,
  DailyTelemetryPoint,
  OfficialOverviewData,
  formatCompact,
} from "../types"

const PLATFORM_LABELS: Record<string, string> = {
  douyin: "抖音",
  xiaohongshu: "小红书",
  bilibili: "B站",
  channels: "视频号",
  weibo: "微博",
  wechat: "公众号",
}

const LOCAL_CRAWLABLE = new Set(["douyin", "xiaohongshu", "bilibili", "channels", "wechat"])

export default function OfficialDataPlatformPage() {
  const params = useParams()
  const { toast } = useToast()
  const platform = String(params?.platform || "douyin").toLowerCase()
  const platformLabel = PLATFORM_LABELS[platform] || platform

  const [days, setDays] = useState(30)
  const [selectedAccountId, setSelectedAccountId] = useState<string>("")
  const [search, setSearch] = useState("")
  const [sort, setSort] = useState("published_at")

  const [loading, setLoading] = useState(true)
  const [crawling, setCrawling] = useState(false)
  const [feishuSyncing, setFeishuSyncing] = useState<"bitable" | "sheet" | null>(null)
  const [feishuUrl, setFeishuUrl] = useState<string | null>(null)
  const [overview, setOverview] = useState<OfficialOverviewData | null>(null)
  const [accounts, setAccounts] = useState<CreatorAccountItem[]>([])
  const [daily, setDaily] = useState<DailyTelemetryPoint[]>([])
  const [works, setWorks] = useState<CreatorWorkItem[]>([])
  const [worksTotal, setWorksTotal] = useState(0)

  const loadData = useCallback(async () => {
    setLoading(true)
    try {
      const dailyParams = new URLSearchParams({ days: String(days), platform })
      if (selectedAccountId) dailyParams.set("account_id", selectedAccountId)

      const workParams = new URLSearchParams({ platform, sort, limit: "200" })
      if (selectedAccountId) workParams.set("account_id", selectedAccountId)
      if (search.trim()) workParams.set("q", search.trim())

      const [ovRes, accRes, dailyRes, worksRes] = await Promise.all([
        fetch(`/api/v1/official-data/overview?days=${days}&platform=${encodeURIComponent(platform)}`, { cache: "no-store" }),
        fetch(`/api/v1/official-data/accounts?platform=${encodeURIComponent(platform)}`, { cache: "no-store" }),
        fetch(`/api/v1/official-data/daily?${dailyParams.toString()}`, { cache: "no-store" }),
        fetch(`/api/v1/official-data/works?${workParams.toString()}`, { cache: "no-store" }),
      ])

      const [ovJson, accJson, dailyJson, worksJson] = await Promise.all([
        ovRes.json().catch(() => null),
        accRes.json().catch(() => null),
        dailyRes.json().catch(() => null),
        worksRes.json().catch(() => null),
      ])

      if (ovRes.ok && ovJson?.data) setOverview(ovJson.data)
      if (accRes.ok && Array.isArray(accJson?.data?.items)) setAccounts(accJson.data.items)
      if (dailyRes.ok && Array.isArray(dailyJson?.data?.items)) setDaily(dailyJson.data.items)
      if (worksRes.ok && worksJson?.data) {
        setWorks(Array.isArray(worksJson.data.items) ? worksJson.data.items : [])
        setWorksTotal(Number(worksJson.data.total || 0))
      }
    } finally {
      setLoading(false)
    }
  }, [days, platform, selectedAccountId, search, sort])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const triggerLocalCrawl = async () => {
    setCrawling(true)
    try {
      const res = await fetch("/api/v1/official-data/crawler/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ platform }),
      })
      const json = await res.json().catch(() => ({}))
      if (!res.ok || json?.success === false) {
        throw new Error(json?.error || `HTTP ${res.status}`)
      }
      const jobId = json?.data?.job_id
      toast({ title: `已启动 ${platformLabel} 本地创作者中心爬虫` })
      for (let i = 0; i < 40 && jobId; i++) {
        await new Promise((r) => setTimeout(r, 2000))
        const pr = await fetch(`/api/v1/official-data/crawler/status/${encodeURIComponent(jobId)}`, { cache: "no-store" })
        const pj = await pr.json().catch(() => ({}))
        const job = pj?.data
        if (job && job.status !== "running") {
          const result = job.result || {}
          if ((result.success_accounts || 0) > 0) {
            toast({ title: `${platformLabel} 深度数据采集完成`, description: `成功同步 ${result.success_accounts} 个账号` })
            void loadData()
          } else {
            const errMsg = result.errors?.[0]?.error || result.error || "请检查该平台账号登录态后重试"
            toast({ variant: "destructive", title: `${platformLabel} 本地采集未成功`, description: errMsg })
          }
          return
        }
      }
    } catch (err) {
      toast({ variant: "destructive", title: "启动本地爬虫失败", description: String(err) })
    } finally {
      setCrawling(false)
    }
  }

  const platSummary = useMemo(
    () => (overview?.platforms || []).find((p) => p.key === platform) || null,
    [overview, platform]
  )
  const cc = overview?.creator_center

  const handleExport = (scope: "all" | "works" | "daily", format: "excel" | "csv") => {
    const params = new URLSearchParams({ scope, format, platform, days: String(days) })
    if (selectedAccountId) params.set("account_id", selectedAccountId)
    const a = document.createElement("a")
    a.href = `/api/v1/official-data/export?${params.toString()}`
    a.download = ""
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    toast({ title: `正在导出${platformLabel}详细报表` })
  }

  const handleFeishuExport = async (target: "bitable" | "sheet") => {
    setFeishuSyncing(target)
    try {
      const res = await fetch("/api/v1/official-data/feishu-export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target,
          platform,
          account_id: selectedAccountId || undefined,
          days,
          reuse_existing: false,
        }),
      })
      const json = await res.json().catch(() => ({}))
      if (!res.ok || json?.success === false || !json?.data?.url) {
        throw new Error(json?.error || `HTTP ${res.status}`)
      }
      setFeishuUrl(json.data.url)
      toast({
        title: `已导出${platformLabel}数据至飞书${target === "bitable" ? "多维表格" : "电子表格"}`,
        description: `${json.data.work_rows ?? 0} 条作品 · ${json.data.daily_rows ?? 0} 天日报`,
      })
    } catch (err) {
      toast({ variant: "destructive", title: "飞书表格导出失败", description: String(err) })
    } finally {
      setFeishuSyncing(null)
    }
  }

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <OfficialBreadcrumb items={[{ label: `${platformLabel}创作者数据` }]} />

      <PageHeader
        title={`${platformLabel}数据`}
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
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadData()}
              disabled={loading}
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <RefreshCw className={cn("mr-1.5 h-3.5 w-3.5", loading && "animate-spin")} />
              刷新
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
                  {feishuSyncing ? "导出飞书…" : `导出${platformLabel}明细`}
                  <ChevronDown className="ml-1.5 h-3 w-3 opacity-60" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-56 border-border bg-black p-1 text-foreground">
                <DropdownMenuItem
                  onClick={() => handleExport("all", "excel")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出完整 Excel（作品+日报）
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => handleExport("works", "csv")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出作品深度明细 (.csv)
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => handleExport("daily", "csv")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出近{days}天日报 (.csv)
                </DropdownMenuItem>
                <DropdownMenuSeparator className="bg-border" />
                <DropdownMenuItem
                  onClick={() => void handleFeishuExport("bitable")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出到飞书多维表格
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => void handleFeishuExport("sheet")}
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
            {LOCAL_CRAWLABLE.has(platform) && (
              <Button
                size="sm"
                disabled={crawling}
                onClick={() => void triggerLocalCrawl()}
                className="h-8 bg-primary px-3 text-xs font-medium text-black"
              >
                {crawling ? (
                  <>
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                    本地爬虫采集中…
                  </>
                ) : (
                  <>
                    <Play className="mr-1.5 h-3.5 w-3.5" />
                    本地爬虫同步{platformLabel}
                  </>
                )}
              </Button>
            )}
            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <Link href="/official-data/collector">
                <Cpu className="mr-1.5 h-3.5 w-3.5" />
                采集中心
              </Link>
            </Button>
          </div>
        }
      />

      {/* Account Scope Switcher */}
      {accounts.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 border border-border bg-card px-3 py-2">
          <span className="mr-1 font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
            账号隔离
          </span>
          <button
            type="button"
            onClick={() => setSelectedAccountId("")}
            className={cn(
              "h-7 border border-border px-2.5 text-xs transition-colors",
              selectedAccountId === ""
                ? "bg-primary font-medium text-black hover:bg-primary hover:text-black"
                : "bg-black text-foreground/75 hover:bg-accent hover:text-foreground"
            )}
          >
            全部{platformLabel}账号 ({accounts.length})
          </button>
          {accounts.map((acc) => (
            <button
              key={acc.public_account_id}
              type="button"
              onClick={() =>
                setSelectedAccountId((prev) => (prev === acc.public_account_id ? "" : acc.public_account_id))
              }
              className={cn(
                "flex h-7 items-center gap-1.5 border border-border px-2.5 text-xs transition-colors",
                selectedAccountId === acc.public_account_id
                  ? "bg-primary font-medium text-black hover:bg-primary hover:text-black"
                  : "bg-black text-foreground/75 hover:bg-accent hover:text-foreground"
              )}
            >
              <span>{acc.account_name}</span>
              <span
                className={cn(
                  "font-terminal text-[10px]",
                  selectedAccountId === acc.public_account_id ? "text-black/70" : "text-muted-foreground"
                )}
              >
                {acc.works_count}篇
              </span>
            </button>
          ))}
        </div>
      )}

      {/* Platform-Tailored Deep KPI Strip */}
      <section className="grid grid-cols-2 gap-px border border-border bg-border md:grid-cols-3 lg:grid-cols-5">
        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
              累计播放 / 阅读
            </span>
            <Activity className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc && cc.views_covered > 0 ? formatCompact(cc.total_views) : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            近{days}天日报 {cc ? formatCompact(cc.daily_views) : "—"}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            {cc ? `${cc.views_covered}/${cc.works_count} 条含真实播放` : "—"}
          </p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
              {platform === "xiaohongshu" ? "平均封面 CTR" : "5秒跳出率均值"}
            </span>
            <Gauge className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {platform === "xiaohongshu"
              ? cc?.avg_cover_ctr !== null && cc?.avg_cover_ctr !== undefined
                ? `${cc.avg_cover_ctr}%`
                : "—"
              : cc?.avg_bounce_rate_5s !== null && cc?.avg_bounce_rate_5s !== undefined
                ? `${cc.avg_bounce_rate_5s}%`
                : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            {platform === "xiaohongshu"
              ? `覆盖 ${cc?.ctr_covered ?? 0} 篇笔记`
              : `5秒完播 ${
                  cc?.avg_bounce_rate_5s !== null && cc?.avg_bounce_rate_5s !== undefined
                    ? `${(100 - cc.avg_bounce_rate_5s).toFixed(1)}%`
                    : "待采"
                }`}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">来自创作者中心作品诊断</p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
              平均完播 · 均播时长
            </span>
            <Gauge className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc?.avg_full_play_rate !== null && cc?.avg_full_play_rate !== undefined
              ? `${cc.avg_full_play_rate}%`
              : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            均播{" "}
            {cc?.avg_play_time_sec !== null && cc?.avg_play_time_sec !== undefined
              ? `${cc.avg_play_time_sec}s`
              : "待采"}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            完播覆盖 {cc?.full_play_covered ?? 0} 条 · 时长覆盖 {cc?.avg_time_covered ?? 0} 条
          </p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
              {platform === "bilibili" ? "硬币 · 弹幕 · 三连" : "互动总量 · 作品涨粉"}
            </span>
            <Users className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {platform === "bilibili"
              ? platSummary && platSummary.works_count > 0
                ? formatCompact(platSummary.total_coins)
                : "—"
              : cc && cc.works_count > 0
                ? formatCompact(cc.total_likes + cc.total_comments + cc.total_shares + cc.total_favorites)
                : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            {platform === "bilibili"
              ? `弹幕 ${formatCompact(platSummary?.total_danmaku ?? 0)} · 收藏 ${formatCompact(cc?.total_favorites ?? 0)}`
              : `作品涨粉 +${formatCompact(platSummary?.total_work_follows ?? 0)}`}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            赞 {formatCompact(cc?.total_likes ?? 0)} · 评 {formatCompact(cc?.total_comments ?? 0)} · 藏{" "}
            {formatCompact(cc?.total_favorites ?? 0)}
          </p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
              作品数 · 粉丝净增
            </span>
            <VideoIcon className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc ? cc.works_count.toLocaleString() : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            近{days}天净增粉 {cc ? (cc.net_followers >= 0 ? `+${cc.net_followers}` : cc.net_followers) : "—"}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            总粉丝 {cc && cc.followers_known_accounts > 0 ? formatCompact(cc.followers_total) : "待日报同步"}
          </p>
        </div>
      </section>

      {/* Platform 30d Daily Trend */}
      <CreatorDailyChart
        data={daily}
        loading={loading}
        days={days}
        onDaysChange={setDays}
        onOpenSetup={() => {
          window.location.href = "/official-data/collector"
        }}
      />

      {/* Platform Works Deep Metrics Table (links to Level 3) */}
      <CreatorWorksPanel
        works={works}
        total={worksTotal}
        loading={loading}
        platform={platform}
        search={search}
        sort={sort}
        hidePlatformFilter
        onPlatformChange={() => {}}
        onSearchChange={setSearch}
        onSortChange={setSort}
      />
    </div>
  )
}
