"use client"

import { useCallback, useEffect, useState } from "react"
import Link from "next/link"
import {
  ArrowUpRight,
  Bot,
  CheckCircle2,
  Database,
  ExternalLink,
  FileSpreadsheet,
  Loader2,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Table2,
  Users,
} from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { useToast } from "@/components/ui/use-toast"

interface OfficialOverview {
  workspace_id?: string
  creator_center?: {
    accounts_count?: number
    followers_total?: number
    works_count?: number
    total_views?: number
    total_likes?: number
    total_comments?: number
    total_shares?: number
    total_favorites?: number
    avg_full_play_rate?: number | null
    last_updated?: string | null
  }
}

interface OfficialAccountItem {
  id: number
  platform: string
  platform_label?: string
  account_name: string
  followers_total?: number | null
  works_count?: number | null
  total_views?: number | null
  total_interactions?: number | null
  last_synced_at?: string | null
}

interface FeishuExportStatus {
  workspace_id?: string
  ready?: boolean
  bots?: Array<{ name?: string; app_id?: string; status?: string }>
  last_bitable?: { url?: string; name?: string; updated_at?: string; rows?: number } | null
  last_sheet?: { url?: string; name?: string; updated_at?: string; rows?: number } | null
}

interface HermesRuntimeStatus {
  running?: boolean
  installed?: boolean
  status?: string
  gateway_running?: boolean
  version?: string | null
}

function fmtNum(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return "—"
  if (Math.abs(v) >= 10000) return `${(v / 10000).toFixed(1)}w`
  return v.toLocaleString("zh-CN")
}

export default function FeishuSyncPage() {
  const { toast } = useToast()
  const [loading, setLoading] = useState(true)
  const [overview, setOverview] = useState<OfficialOverview | null>(null)
  const [accounts, setAccounts] = useState<OfficialAccountItem[]>([])
  const [feishuStatus, setFeishuStatus] = useState<FeishuExportStatus | null>(null)
  const [hermesRuntime, setHermesRuntime] = useState<HermesRuntimeStatus | null>(null)
  const [syncingTarget, setSyncingTarget] = useState<string | null>(null)
  const [lastResult, setLastResult] = useState<{ target: string; message: string; url?: string; ok: boolean } | null>(null)

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [ovRes, accRes, fsRes, hmRes] = await Promise.allSettled([
        fetch("/api/v1/official-data/overview", { cache: "no-store" }),
        fetch("/api/v1/official-data/accounts", { cache: "no-store" }),
        fetch("/api/v1/official-data/feishu-export/status", { cache: "no-store" }),
        fetch("/api/v1/agent/config/hermes/runtime", { cache: "no-store" }),
      ])

      if (ovRes.status === "fulfilled" && ovRes.value.ok) {
        const json = await ovRes.value.json()
        setOverview(json?.data || null)
      }
      if (accRes.status === "fulfilled" && accRes.value.ok) {
        const json = await accRes.value.json()
        setAccounts(Array.isArray(json?.data?.items) ? json.data.items : [])
      }
      if (fsRes.status === "fulfilled" && fsRes.value.ok) {
        const json = await fsRes.value.json()
        setFeishuStatus(json?.data || null)
      }
      if (hmRes.status === "fulfilled" && hmRes.value.ok) {
        const json = await hmRes.value.json()
        setHermesRuntime(json?.data || json || null)
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const triggerSync = async (kind: "official_bitable" | "official_sheet" | "sentiment_bitable") => {
    setSyncingTarget(kind)
    setLastResult(null)
    try {
      const isSentiment = kind === "sentiment_bitable"
      const endpoint = isSentiment ? "/api/v1/sentiment/feishu-export" : "/api/v1/official-data/feishu-export"
      const target = kind === "official_sheet" ? "sheet" : "bitable"
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(isSentiment ? { target } : { target, days: 30 }),
      })
      const json = await res.json().catch(() => ({}))
      if (res.ok && json?.success !== false) {
        const url = json?.data?.url || json?.url
        const msg = json?.message || (target === "bitable" ? "已同步至飞书多维表格（妙搭数据源已更新）" : "已同步至飞书电子表格")
        setLastResult({ target: kind, message: msg, url, ok: true })
        toast({ title: "飞书同步成功", description: msg })
        await loadAll()
      } else {
        const msg = json?.detail || json?.message || json?.error || "当前工作区尚未配置飞书应用凭据或目标多维表格"
        setLastResult({ target: kind, message: String(msg), ok: false })
        toast({ title: "飞书同步未执行", description: String(msg), variant: "destructive" })
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "网络请求失败"
      setLastResult({ target: kind, message: msg, ok: false })
      toast({ title: "同步请求异常", description: msg, variant: "destructive" })
    } finally {
      setSyncingTarget(null)
    }
  }

  const cc = overview?.creator_center
  const totalInteractions =
    (cc?.total_likes || 0) + (cc?.total_comments || 0) + (cc?.total_shares || 0) + (cc?.total_favorites || 0)
  const bots = feishuStatus?.bots || []
  const hermesOnline = Boolean(hermesRuntime?.running || hermesRuntime?.gateway_running)

  return (
    <div className="space-y-6 pb-10">
      <PageHeader
        eyebrow="FEISHU BITABLE · MIAODA · BOT AUTOMATION"
        title="飞书协同与数据推送"
        description="官号经营数据与品牌舆情一键落盘飞书多维表格，直接驱动妙搭管理看板；配合飞书 Bot 在群内完成账号巡检、草稿预览与审批发布。"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新状态
            </Button>
            <Button
              size="sm"
              onClick={() => void triggerSync("official_bitable")}
              disabled={syncingTarget !== null}
            >
              {syncingTarget === "official_bitable" ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Table2 className="mr-1.5 h-3.5 w-3.5" />
              )}
              同步至飞书多维表格
            </Button>
          </div>
        }
      />

      {/* KPI Row */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-border/70 bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>待推送官号总播放</span>
            <Database className="h-3.5 w-3.5 text-muted-foreground/70" />
          </div>
          <div className="mt-2 text-2xl font-semibold tabular-nums tracking-tight">
            {fmtNum(cc?.total_views)}
          </div>
          <div className="mt-1 text-xs text-muted-foreground">
            覆盖 {cc?.works_count ?? 0} 条作品 · 互动 {fmtNum(totalInteractions)}
          </div>
        </div>

        <div className="rounded-xl border border-border/70 bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>官号矩阵规模</span>
            <Users className="h-3.5 w-3.5 text-muted-foreground/70" />
          </div>
          <div className="mt-2 text-2xl font-semibold tabular-nums tracking-tight">
            {cc?.accounts_count ?? accounts.length} 个官号
          </div>
          <div className="mt-1 text-xs text-muted-foreground">
            累计粉丝 {fmtNum(cc?.followers_total)} · 完播率 {cc?.avg_full_play_rate != null ? `${cc.avg_full_play_rate}%` : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-border/70 bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>多维表格 / 妙搭管道</span>
            <Badge variant={feishuStatus?.ready ? "default" : "secondary"} className="text-[10px]">
              {feishuStatus?.ready ? "已就绪" : "待绑定应用"}
            </Badge>
          </div>
          <div className="mt-2 text-xl font-semibold tracking-tight">
            {feishuStatus?.last_bitable?.name || "官号经营多维表格"}
          </div>
          <div className="mt-1 text-xs text-muted-foreground">
            {feishuStatus?.last_bitable?.updated_at
              ? `上次写入：${feishuStatus.last_bitable.updated_at}`
              : `工作区 ${feishuStatus?.workspace_id || overview?.workspace_id || "ws-01"} · 支持 Bitable & Sheet`}
          </div>
        </div>

        <div className="rounded-xl border border-border/70 bg-card/60 p-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>飞书 Bot / Hermes 协同</span>
            <Badge variant={hermesOnline ? "default" : "secondary"} className="text-[10px]">
              {hermesOnline ? "运行中" : "已接入"}
            </Badge>
          </div>
          <div className="mt-2 text-xl font-semibold tracking-tight">
            {bots.length > 0 ? `${bots.length} 个飞书应用` : "Hermes 飞书桥接"}
          </div>
          <div className="mt-1 text-xs text-muted-foreground">
            支持群内指令巡检、草稿预览与审批回写
          </div>
        </div>
      </div>

      {lastResult && (
        <div
          className={`flex items-center justify-between rounded-xl border px-4 py-3 text-sm ${
            lastResult.ok
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-amber-500/30 bg-amber-500/10 text-amber-200"
          }`}
        >
          <div className="flex items-center gap-2">
            {lastResult.ok ? <CheckCircle2 className="h-4 w-4 shrink-0" /> : <ShieldAlert className="h-4 w-4 shrink-0" />}
            <span>{lastResult.message}</span>
          </div>
          {lastResult.url && (
            <a
              href={lastResult.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs underline underline-offset-4"
            >
              打开飞书表格 <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </div>
      )}

      {/* Main 2-column content */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Official accounts -> Feishu Bitable / Miaoda */}
        <div className="space-y-4 rounded-xl border border-border/70 bg-card/60 p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-3">
            <div>
              <h2 className="text-base font-semibold">官号数据 → 飞书多维表格 & 妙搭数据源</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">
                以下为当前工作区实时入库的官方创作者中心明细，一键写入多维表格后自动驱动妙搭经营看板
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => void triggerSync("official_sheet")}
                disabled={syncingTarget !== null}
              >
                {syncingTarget === "official_sheet" ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <FileSpreadsheet className="mr-1.5 h-3.5 w-3.5" />
                )}
                同步电子表格
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void triggerSync("sentiment_bitable")}
                disabled={syncingTarget !== null}
              >
                {syncingTarget === "sentiment_bitable" ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <ShieldAlert className="mr-1.5 h-3.5 w-3.5" />
                )}
                推送舆情表
              </Button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-border/60 text-xs text-muted-foreground">
                  <th className="py-2.5 pr-3 font-medium">平台 / 官方账号</th>
                  <th className="py-2.5 px-3 font-medium text-right">作品数</th>
                  <th className="py-2.5 px-3 font-medium text-right">累计播放</th>
                  <th className="py-2.5 px-3 font-medium text-right">粉丝数</th>
                  <th className="py-2.5 pl-3 font-medium text-right">最近采集</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {accounts.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-8 text-center text-xs text-muted-foreground">
                      {loading ? "正在加载当前工作区官号数据..." : "当前工作区暂无已采集官号数据"}
                    </td>
                  </tr>
                ) : (
                  accounts.map((acc) => (
                    <tr key={acc.id} className="hover:bg-muted/30">
                      <td className="py-3 pr-3">
                        <div className="flex items-center gap-2">
                          <Badge variant="outline" className="text-[11px] font-normal">
                            {acc.platform_label || acc.platform}
                          </Badge>
                          <span className="font-medium text-foreground">{acc.account_name}</span>
                        </div>
                      </td>
                      <td className="py-3 px-3 text-right tabular-nums">{acc.works_count ?? 0}</td>
                      <td className="py-3 px-3 text-right font-medium tabular-nums">{fmtNum(acc.total_views)}</td>
                      <td className="py-3 px-3 text-right tabular-nums text-muted-foreground">
                        {fmtNum(acc.followers_total)}
                      </td>
                      <td className="py-3 pl-3 text-right font-mono text-xs text-muted-foreground">
                        {acc.last_synced_at ? acc.last_synced_at.slice(5, 16) : "—"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-3 text-xs text-muted-foreground">
            <span>数据链路：Prism 创作者采集 → Feishu Bitable API → 妙搭管理驾驶舱</span>
            <Link href="/official-data" className="inline-flex items-center gap-1 text-foreground hover:underline">
              查看官方数据中台明细 <ArrowUpRight className="h-3.5 w-3.5" />
            </Link>
          </div>
        </div>

        {/* Right: Feishu Bot task execution loop */}
        <div className="space-y-4 rounded-xl border border-border/70 bg-card/60 p-5 lg:col-span-5">
          <div className="flex items-center justify-between border-b border-border/60 pb-3">
            <div>
              <h2 className="text-base font-semibold">飞书 Bot 群聊任务闭环</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">
                通过内置 Hermes Agent 与飞书桥接，群内直接下发运营指令并回传核对证据
              </p>
            </div>
            <Bot className="h-4 w-4 text-muted-foreground" />
          </div>

          <div className="space-y-3">
            {[
              {
                step: "01",
                title: "多平台账号在线巡检",
                desc: "群内 @Bot 一键实测当前工作区抖音 / 视频号 / 小红书 / B站登录态，掉线即时提醒。",
                href: "/account",
                cta: "账号矩阵",
              },
              {
                step: "02",
                title: "官号与舆情数据定时回传",
                desc: "自动汇总各平台播放、完播与高风险舆情，落盘飞书多维表格并刷新妙搭看板。",
                href: "/sentiment",
                cta: "舆情监控",
              },
              {
                step: "03",
                title: "定稿存草稿与预览截图核对",
                desc: "严格按定稿标题/正文/AI 声明自动存草稿，群内回发预览截图与手机预览码。",
                href: "/publish/matrix",
                cta: "矩阵发布",
              },
              {
                step: "04",
                title: "负责人群内批准后执行发布",
                desc: "仅在业务负责人明确确认后触发真实发布或定时分发，发布后自动回读作品链接。",
                href: "/ai-agent",
                cta: "Hermes 工作台",
              },
            ].map((item) => (
              <div
                key={item.step}
                className="flex items-start justify-between gap-3 rounded-lg border border-border/60 bg-background/50 p-3.5 transition-colors hover:border-border"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[11px] text-muted-foreground">{item.step}</span>
                    <span className="text-sm font-medium text-foreground">{item.title}</span>
                  </div>
                  <p className="text-xs leading-relaxed text-muted-foreground">{item.desc}</p>
                </div>
                <Link
                  href={item.href}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border/70 px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:border-foreground/40 hover:text-foreground"
                >
                  {item.cta}
                  <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            ))}
          </div>

          <div className="flex items-center justify-between rounded-lg border border-border/60 bg-muted/20 px-3.5 py-2.5 text-xs">
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              <Sparkles className="h-3.5 w-3.5 text-foreground" />
              工作区：{overview?.workspace_id || "ws-01"} · 最近采集：{cc?.last_updated?.slice(5, 16) || "实时"}
            </span>
            <Link href="/ai-agent" className="inline-flex items-center gap-1 font-medium text-foreground hover:underline">
              <Send className="h-3 w-3" /> 打开 Bot 控制台
            </Link>
          </div>
        </div>
      </div>
    </div>
  )
}
