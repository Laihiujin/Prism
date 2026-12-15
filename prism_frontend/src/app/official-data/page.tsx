"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  ChevronDown,
  Cpu,
  Database,
  Download,
  Gauge,
  Landmark,
  Loader2,
  Play,
  RefreshCw,
  Users,
  Video as VideoIcon,
} from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Badge } from "@/components/ui/badge"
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

import { CreatorDailyChart } from "./components/creator-daily-chart"
import { OfficialBreadcrumb } from "./components/official-breadcrumb"
import {
  CREATOR_PLATFORM_ICONS,
  CreatorAccountItem,
  DailyTelemetryPoint,
  OfficialOverviewData,
  formatCompact,
} from "./types"

export default function OfficialDataOverviewPage() {
  const { toast } = useToast()
  const [days, setDays] = useState(30)
  const [loading, setLoading] = useState(true)
  const [overview, setOverview] = useState<OfficialOverviewData | null>(null)
  const [accounts, setAccounts] = useState<CreatorAccountItem[]>([])
  const [daily, setDaily] = useState<DailyTelemetryPoint[]>([])
  const [crawlingPlatform, setCrawlingPlatform] = useState<string | null>(null)
  const [feishuSyncing, setFeishuSyncing] = useState<"bitable" | "sheet" | null>(null)
  const [feishuDoc, setFeishuDoc] = useState<{ target: "bitable" | "sheet"; url: string; title: string; synced_at?: string } | null>(null)

  const loadData = useCallback(async (d: number) => {
    setLoading(true)
    try {
      const [ovRes, accRes, dailyRes, fsRes] = await Promise.all([
        fetch(`/api/v1/official-data/overview?days=${d}`, { cache: "no-store" }),
        fetch("/api/v1/official-data/accounts", { cache: "no-store" }),
        fetch(`/api/v1/official-data/daily?days=${d}`, { cache: "no-store" }),
        fetch("/api/v1/official-data/feishu-export/status", { cache: "no-store" }),
      ])
      const [ovJson, accJson, dailyJson, fsJson] = await Promise.all([
        ovRes.json().catch(() => null),
        accRes.json().catch(() => null),
        dailyRes.json().catch(() => null),
        fsRes.json().catch(() => null),
      ])
      if (ovRes.ok && ovJson?.data) setOverview(ovJson.data)
      if (accRes.ok && Array.isArray(accJson?.data?.items)) setAccounts(accJson.data.items)
      if (dailyRes.ok && Array.isArray(dailyJson?.data?.items)) setDaily(dailyJson.data.items)
      if (fsRes.ok && fsJson?.data) {
        const latest = fsJson.data.last_bitable || fsJson.data.last_sheet
        if (latest?.url) {
          setFeishuDoc({
            target: fsJson.data.last_bitable ? "bitable" : "sheet",
            url: latest.url,
            title: latest.title || "飞书官方数据表",
            synced_at: latest.synced_at,
          })
        }
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadData(days)
  }, [days, loadData])

  const triggerQuickCrawl = async (platform: string, label: string) => {
    setCrawlingPlatform(platform)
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
      toast({ title: `已启动 ${label} 本地创作者中心爬虫`, description: "正在后台拉取深度指标与日报…" })
      for (let i = 0; i < 35 && jobId; i++) {
        await new Promise((r) => setTimeout(r, 2000))
        const pr = await fetch(`/api/v1/official-data/crawler/status/${encodeURIComponent(jobId)}`, { cache: "no-store" })
        const pj = await pr.json().catch(() => ({}))
        const job = pj?.data
        if (job && job.status !== "running") {
          const result = job.result || {}
          if ((result.success_accounts || 0) > 0) {
            toast({ title: `${label} 深度数据采集完成`, description: `成功同步 ${result.success_accounts} 个账号` })
            void loadData(days)
          } else {
            const errMsg = result.errors?.[0]?.error || result.error || "请检查该平台账号登录态后重试"
            toast({ variant: "destructive", title: `${label} 本地采集未成功`, description: errMsg })
          }
          return
        }
      }
    } catch (err) {
      toast({ variant: "destructive", title: "采集启动失败", description: String(err) })
    } finally {
      setCrawlingPlatform(null)
    }
  }

  const corePlatforms = useMemo(
    () => overview?.platforms || [],
    [overview]
  )

  const handleMiaodaExport = async () => {
    // 地址与密钥已在服务端配置好（设置 → 数据中台，或 PRISM_MIAODA_URL），不再弹框手填。
    setFeishuSyncing("bitable")
    try {
      const res = await fetch("/api/v1/official-data/miaoda-export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ days }),
      })
      const json = await res.json().catch(() => ({}))
      if (!res.ok || json?.success === false) {
        throw new Error(json?.error || `HTTP ${res.status}`)
      }
      toast({
        title: "已推送到飞书妙搭",
        description: `成功同步 ${json.data?.pushed_accounts ?? 0} / ${json.data?.total_accounts ?? 0} 个账号 · ${json.data?.pushed_works ?? 0} 条作品`,
      })
    } catch (err) {
      toast({ variant: "destructive", title: "飞书妙搭推送失败", description: String(err) })
    } finally {
      setFeishuSyncing(null)
    }
  }

  const handleExport = (scope: "all" | "works" | "daily", format: "excel" | "csv") => {
    const params = new URLSearchParams({ scope, format, days: String(days) })
    const url = `/api/v1/official-data/export?${params.toString()}`
    const a = document.createElement("a")
    a.href = url
    a.download = ""
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    toast({ title: "正在导出详细报表" })
  }

  const handleFeishuExport = async (target: "bitable" | "sheet") => {
    setFeishuSyncing(target)
    try {
      const res = await fetch("/api/v1/official-data/feishu-export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target, days, reuse_existing: true }),
      })
      const json = await res.json().catch(() => ({}))
      if (!res.ok || json?.success === false || !json?.data?.url) {
        throw new Error(json?.error || `HTTP ${res.status}`)
      }
      const d = json.data
      setFeishuDoc({
        target,
        url: d.url,
        title: d.title || (target === "bitable" ? "飞书多维表格" : "飞书电子表格"),
        synced_at: d.synced_at,
      })
      toast({
        title: target === "bitable" ? "已同步至飞书多维表格" : "已导出为飞书电子表格",
        description: `${d.work_rows ?? 0} 条作品 · ${d.daily_rows ?? 0} 天日报（已开组织内可编辑）`,
      })
    } catch (err) {
      toast({ variant: "destructive", title: "飞书表格导出失败", description: String(err) })
    } finally {
      setFeishuSyncing(null)
    }
  }

  const cc = overview?.creator_center
  const tk = overview?.tikhub_hub

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <OfficialBreadcrumb items={[{ label: "总览" }]} />

      <PageHeader
        title="官方数据中台"
        icon={<Landmark className="h-5 w-5" />}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadData(days)}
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
                  {feishuSyncing === "bitable"
                    ? "同步多维表格…"
                    : feishuSyncing === "sheet"
                      ? "导出飞书表格…"
                      : "导出明细"}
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
                  同步到飞书多维表格（自动更新）
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => void handleFeishuExport("sheet")}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  导出为飞书电子表格（新建）
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => void handleMiaodaExport()}
                  className="cursor-pointer text-xs focus:bg-accent"
                >
                  推送到飞书妙搭（全量官媒）
                </DropdownMenuItem>
                {feishuDoc?.url && (
                  <>
                    <DropdownMenuSeparator className="bg-border" />
                    <DropdownMenuItem asChild className="cursor-pointer text-xs focus:bg-accent">
                      <a href={feishuDoc.url} target="_blank" rel="noreferrer" className="flex items-center justify-between">
                        <span className="truncate">
                          打开最近飞书{feishuDoc.target === "bitable" ? "多维表格" : "表格"}
                        </span>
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
              <Link href="/official-data/collector">
                <Cpu className="mr-1.5 h-3.5 w-3.5" />
                采集中心
              </Link>
            </Button>
            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <Link href="/analytics">
                <BarChart3 className="mr-1.5 h-3.5 w-3.5" />
                数据中心
              </Link>
            </Button>
          </div>
        }
      />

      {/* Executive KPI Bento Strip */}
      <section className="grid grid-cols-2 gap-px border border-border bg-border md:grid-cols-3 lg:grid-cols-5">
        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
              创作者中心作品
            </span>
            <VideoIcon className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc ? cc.works_count.toLocaleString() : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            {cc ? `${cc.accounts_count} 个官方账号 · ${cc.views_covered} 条含播放` : "加载中…"}
          </p>
          <p className="mt-0.5 truncate text-[10px] text-muted-foreground">
            {cc?.last_updated ? `最近同步 ${cc.last_updated}` : "尚未同步"}
          </p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
              创作者累计播放/阅读
            </span>
            <Activity className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc && cc.works_count > 0 ? formatCompact(cc.total_views) : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            近{days}天日报 {cc ? formatCompact(cc.daily_views) : "—"}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            {cc ? `已沉淀 ${cc.daily_days} 天日级运营快照` : "—"}
          </p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
              留存诊断均值
            </span>
            <Gauge className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc?.avg_full_play_rate !== null && cc?.avg_full_play_rate !== undefined
              ? `${cc.avg_full_play_rate}%`
              : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            5秒跳出{" "}
            {cc?.avg_bounce_rate_5s !== null && cc?.avg_bounce_rate_5s !== undefined
              ? `${cc.avg_bounce_rate_5s}%`
              : "待采"}{" "}
            · 均播{" "}
            {cc?.avg_play_time_sec !== null && cc?.avg_play_time_sec !== undefined
              ? `${cc.avg_play_time_sec}s`
              : "待采"}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            CTR{" "}
            {cc?.avg_cover_ctr !== null && cc?.avg_cover_ctr !== undefined ? `${cc.avg_cover_ctr}%` : "待采"} · 完播覆盖{" "}
            {cc?.full_play_covered ?? 0} 条
          </p>
        </div>

        <div className="bg-card px-4 py-3.5">
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
              粉丝总量 · 净增
            </span>
            <Users className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {cc && cc.followers_known_accounts > 0 ? formatCompact(cc.followers_total) : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            近{days}天净增 {cc ? (cc.net_followers >= 0 ? `+${cc.net_followers}` : cc.net_followers) : "—"}
          </p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            主页访问 {cc ? formatCompact(cc.profile_visits) : "—"}
          </p>
        </div>

        <Link
          href="/official-data/commercial"
          className="group block bg-card px-4 py-3.5 transition-colors hover:bg-accent/50"
        >
          <div className="flex items-center justify-between">
            <span className="font-terminal text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
              商业接口 (TikHub)
            </span>
            <Database className="h-3.5 w-3.5 text-foreground/60" />
          </div>
          <div className="mt-2 font-terminal text-xl font-semibold tabular-nums text-foreground xl:text-2xl">
            {tk ? `${tk.snapshot_count} 次` : "—"}
          </div>
          <p className="mt-1 font-terminal text-[11px] tabular-nums text-foreground/80">
            {tk?.configured ? "TikHub 已配置" : "未配置"} · 回收 {tk?.item_count ?? 0} 条
          </p>
          <p className="mt-0.5 inline-flex items-center gap-1 text-[10px] text-muted-foreground group-hover:text-foreground">
            进入巨量/星图/蒲公英/花火
            <ArrowUpRight className="h-3 w-3" />
          </p>
        </Link>
      </section>

      {/* Core 4 Platforms Deep Drill-down Cards */}
      <section className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
              核心四平台创作者中心矩阵（点击进入二级深度工作台）
            </h2>
            <p className="text-[11px] text-muted-foreground">
              抖音 · 小红书 · B站 · 视频号 — 直接对比各平台创作者中心深度诊断指标与采集覆盖
            </p>
          </div>
          <Link
            href="/official-data/collector"
            className="inline-flex items-center gap-1 font-terminal text-[11px] text-muted-foreground hover:text-foreground"
          >
            服务端采集中心
            <ArrowUpRight className="h-3 w-3" />
          </Link>
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          {corePlatforms.map((plat) => {
            const isBusy = crawlingPlatform === plat.key
            return (
              <div key={plat.key} className="flex flex-col justify-between border border-border bg-card">
                <div className="flex items-center justify-between gap-3 border-b border-border/70 px-4 py-3">
                  <div className="flex items-center gap-2.5">
                    <div className="flex h-8 w-8 items-center justify-center border border-border bg-black">
                      <Image
                        src={CREATOR_PLATFORM_ICONS[plat.key] || "/Tiktok.svg"}
                        alt={plat.label}
                        width={16}
                        height={16}
                        className="object-contain"
                      />
                    </div>
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-foreground">{plat.label}创作者中心</span>
                        <Badge
                          variant="outline"
                          className="border-border bg-black px-1.5 py-0 font-terminal text-[10px] text-muted-foreground"
                        >
                          {plat.accounts_count} 账号 · {plat.works_count} 作品
                        </Badge>
                      </div>
                      <p className="font-terminal text-[10px] text-muted-foreground">
                        {plat.last_synced_at
                          ? `最近直采 ${plat.last_synced_at}`
                          : plat.analytics_videos_count > 0
                            ? `数据中心现有 ${plat.analytics_videos_count} 条基础数据（待创作者后台深度采集）`
                            : "尚未同步创作者中心数据"}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={crawlingPlatform !== null}
                      onClick={() => void triggerQuickCrawl(plat.key, plat.label)}
                      title="启动本地创作者中心爬虫"
                      className="h-7 border-border bg-black px-2 text-[11px] hover:border-border hover:bg-accent"
                    >
                      {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
                      <span className="ml-1">直采</span>
                    </Button>
                    <Button asChild size="sm" className="h-7 bg-primary px-2.5 text-[11px] font-medium text-black">
                      <Link href={`/official-data/${plat.key}`}>
                        深度分析
                        <ArrowUpRight className="ml-1 h-3 w-3" />
                      </Link>
                    </Button>
                  </div>
                </div>

                {/* Deep Metrics Grid per Platform */}
                <div className="grid grid-cols-4 gap-px bg-border/70">
                  <div className="bg-black/60 px-3 py-2.5">
                    <div className="font-terminal text-[10px] text-muted-foreground">播放/阅读</div>
                    <div className="mt-1 font-terminal text-sm font-semibold tabular-nums text-foreground">
                      {plat.views_covered > 0 ? formatCompact(plat.total_views) : "—"}
                    </div>
                  </div>
                  <div className="bg-black/60 px-3 py-2.5">
                    <div className="font-terminal text-[10px] text-muted-foreground">
                      {plat.key === "douyin"
                        ? "5秒跳出率"
                        : plat.key === "xiaohongshu"
                          ? "封面 CTR"
                          : plat.key === "bilibili"
                            ? "硬币 / 弹幕"
                            : "平均完播率"}
                    </div>
                    <div className="mt-1 font-terminal text-sm font-semibold tabular-nums text-foreground">
                      {plat.key === "douyin"
                        ? plat.avg_bounce_rate_5s !== null && plat.avg_bounce_rate_5s !== undefined
                          ? `${plat.avg_bounce_rate_5s}%`
                          : "—"
                        : plat.key === "xiaohongshu"
                          ? plat.avg_cover_ctr !== null && plat.avg_cover_ctr !== undefined
                            ? `${plat.avg_cover_ctr}%`
                            : "—"
                          : plat.key === "bilibili"
                            ? plat.works_count > 0
                              ? `${formatCompact(plat.total_coins)} / ${formatCompact(plat.total_danmaku)}`
                              : "—"
                            : plat.avg_full_play_rate !== null
                              ? `${plat.avg_full_play_rate}%`
                              : "—"}
                    </div>
                  </div>
                  <div className="bg-black/60 px-3 py-2.5">
                    <div className="font-terminal text-[10px] text-muted-foreground">
                      {plat.key === "bilibili" ? "平均完播" : "均播时长"}
                    </div>
                    <div className="mt-1 font-terminal text-sm font-semibold tabular-nums text-foreground">
                      {plat.key === "bilibili"
                        ? plat.avg_full_play_rate !== null
                          ? `${plat.avg_full_play_rate}%`
                          : "—"
                        : plat.avg_play_time_sec !== null
                          ? `${plat.avg_play_time_sec}s`
                          : "—"}
                    </div>
                  </div>
                  <div className="bg-black/60 px-3 py-2.5">
                    <div className="font-terminal text-[10px] text-muted-foreground">近{days}天净增粉</div>
                    <div className="mt-1 font-terminal text-sm font-semibold tabular-nums text-foreground">
                      {plat.daily_rows > 0
                        ? plat.net_followers >= 0
                          ? `+${plat.net_followers}`
                          : plat.net_followers
                        : "—"}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 border-t border-border/70 px-4 py-2 text-[10px] text-muted-foreground">
                  <span className="font-terminal uppercase text-foreground/60">专业字段：</span>
                  {plat.work_fields.slice(0, 6).map((f) => (
                    <span key={f} className="border border-border/70 bg-black px-1.5 py-0.5">
                      {f}
                    </span>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      </section>

      {/* 30d Daily Telemetry Chart */}
      <CreatorDailyChart
        data={daily}
        loading={loading}
        days={days}
        onDaysChange={setDays}
        onOpenSetup={() => {
          window.location.href = "/official-data/collector"
        }}
      />

      {/* Synced Official Accounts Matrix */}
      <section className="border border-border bg-card">
        <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div>
            <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
              已接入创作者中心账号（按官方永久 ID 隔离）
            </h2>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              同一平台多账号互不串号，点击进入对应平台工作台查看全部作品与专业诊断
            </p>
          </div>
          <span className="font-terminal text-[11px] text-muted-foreground">{accounts.length} 个账号</span>
        </div>

        {accounts.length === 0 ? (
          <div className="px-4 py-10 text-center text-xs text-muted-foreground">
            尚未采集到创作者中心数据。点击上方平台卡片的「直采」，或前往{" "}
            <Link href="/official-data/collector" className="text-foreground underline underline-offset-4">
              采集中心
            </Link>{" "}
            执行服务端 / CLI 自动采集。
          </div>
        ) : (
          <div className="grid gap-px bg-border sm:grid-cols-2 lg:grid-cols-3">
            {accounts.map((acc) => (
              <Link
                key={`${acc.platform}-${acc.public_account_id}`}
                href={`/official-data/${encodeURIComponent(acc.platform)}`}
                className="flex flex-col justify-between gap-2 bg-card p-3.5 transition-colors hover:bg-accent/45"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    {CREATOR_PLATFORM_ICONS[acc.platform] && (
                      <Image
                        src={CREATOR_PLATFORM_ICONS[acc.platform]}
                        alt={acc.platform_label}
                        width={14}
                        height={14}
                        className="shrink-0 object-contain"
                      />
                    )}
                    <span className="truncate text-xs font-semibold text-foreground">{acc.account_name}</span>
                  </div>
                  <Badge variant="outline" className="border-border bg-black font-terminal text-[10px]">
                    {acc.platform_label}
                  </Badge>
                </div>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-terminal text-[11px] tabular-nums text-muted-foreground">
                  <span>粉丝 {acc.followers_total !== null ? formatCompact(acc.followers_total) : "—"}</span>
                  <span>作品 {acc.works_count}</span>
                  <span>日报 {acc.daily_count}天</span>
                  <span>播放 {formatCompact(acc.total_views)}</span>
                </div>
                <div className="flex items-center justify-between font-terminal text-[10px] text-muted-foreground/80">
                  <span className="truncate">ID: {acc.public_account_id}</span>
                  <span>{acc.last_synced_at || "—"}</span>
                </div>
              </Link>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
