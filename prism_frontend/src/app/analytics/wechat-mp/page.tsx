"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import {
  CheckCircle2,
  ExternalLink,
  Landmark,
  Loader2,
  Play,
  RefreshCw,
  UserPlus,
} from "lucide-react"

import { PageHeader, PageSection } from "@/components/layout/page-scaffold"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useToast } from "@/components/ui/use-toast"
import { cn } from "@/lib/utils"

/* -------------------------------------------------------------------------- */
/* 类型与防御解析                                                              */
/* -------------------------------------------------------------------------- */

type BoundWechatAccount = {
  id: string
  userId: string
  name: string
  avatar: string | null
  note: string | null
  loginStatus: string
  lastChecked: string | null
}

type WechatArticle = {
  key: string
  title: string
  publish: string | null
  reads: number | null
  likes: number | null
  comments: number | null
  shares: number | null
  collects: number | null
  url: string | null
  cover: string | null
  nickname: string | null
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asString(value: unknown): string | null {
  if (typeof value === "string") {
    const trimmed = value.trim()
    return trimmed ? trimmed : null
  }
  return null
}

function asNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function parseJsonRecord(value: unknown): Record<string, unknown> | null {
  const direct = asRecord(value)
  if (direct) return direct
  if (typeof value === "string" && value.trim()) {
    try {
      return asRecord(JSON.parse(value))
    } catch {
      return null
    }
  }
  return null
}

function errorText(payload: unknown): string | null {
  const record = asRecord(payload)
  if (!record) return null
  return asString(record.detail) ?? asString(record.error) ?? asString(record.message)
}

function formatMetric(value: number | null): string {
  if (value === null) return "-"
  return value.toLocaleString("zh-CN")
}

function formatTime(value: string | null): string {
  if (!value) return "-"
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
}

function normalizeArticle(entry: unknown, index: number): WechatArticle | null {
  const record = asRecord(entry)
  if (!record) return null
  const raw = parseJsonRecord(record.raw_data ?? record.rawData)
  const title = asString(record.title) ?? asString(raw?.title) ?? "(无标题)"
  const url =
    asString(record.video_url) ??
    asString(record.videoUrl) ??
    asString(record.url) ??
    asString(raw?.url) ??
    asString(raw?.link)
  const accountFallback = asString(record.account_id) ?? asString(record.accountId)
  const nickname =
    asString(record.account_name) ??
    asString(record.author) ??
    asString(raw?.nickname) ??
    asString(raw?.account_name) ??
    (accountFallback ? accountFallback.replace(/^wechat_mp:/, "") : null)
  const reads = asNumber(record.play_count) ?? asNumber(record.views) ?? asNumber(raw?.read_num)
  const likes = asNumber(record.like_count) ?? asNumber(record.likes) ?? asNumber(raw?.like_num)
  const comments = asNumber(record.comment_count) ?? asNumber(record.comments) ?? asNumber(raw?.comment_num)
  const shares = asNumber(record.share_count) ?? asNumber(record.shares) ?? asNumber(raw?.share_num)
  const collects = asNumber(record.collect_count) ?? asNumber(record.collects) ?? asNumber(raw?.collect_num)
  const publish =
    asString(record.publish_date) ??
    asString(record.publishedAt) ??
    asString(record.publish_time) ??
    asString(record.collected_at)
  const cover = asString(record.thumbnail) ?? asString(record.cover) ?? asString(raw?.cover)
  const key =
    String(record.video_id ?? record.id ?? url ?? `${title}-${index}`)

  return {
    key,
    title,
    publish,
    reads,
    likes,
    comments,
    shares,
    collects,
    url,
    cover,
    nickname,
  }
}

function sumMetric(articles: WechatArticle[], field: "reads" | "likes" | "shares"): number | null {
  const values = articles.map((item) => item[field]).filter((v): v is number => v !== null)
  if (values.length === 0) return null
  return values.reduce((sum, value) => sum + value, 0)
}

function accountTypeLabel(note: string | null): string {
  if (!note) return "公众号"
  if (note.includes("服务号")) return "服务号"
  if (note.includes("订阅号")) return "订阅号"
  return "公众号"
}

/* -------------------------------------------------------------------------- */
/* 页面                                                                        */
/* -------------------------------------------------------------------------- */

export default function WechatMpAnalyticsPage() {
  const { toast } = useToast()

  const [accountsLoading, setAccountsLoading] = useState(true)
  const [accountsError, setAccountsError] = useState<string | null>(null)
  const [accounts, setAccounts] = useState<BoundWechatAccount[]>([])

  const [collectingTarget, setCollectingTarget] = useState<string | null>(null)
  const [collectError, setCollectError] = useState<string | null>(null)
  const [collectNotice, setCollectNotice] = useState<string | null>(null)

  const [articlesLoading, setArticlesLoading] = useState(true)
  const [articlesError, setArticlesError] = useState<string | null>(null)
  const [articles, setArticles] = useState<WechatArticle[]>([])

  const loadAccounts = useCallback(async () => {
    setAccountsLoading(true)
    setAccountsError(null)
    try {
      const response = await fetch("/api/v1/accounts?limit=1000", { cache: "no-store" })
      const payload: unknown = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(errorText(payload) || `账号列表读取失败（HTTP ${response.status}）`)
      }
      const rec = asRecord(payload)
      const items = Array.isArray(rec?.items)
        ? (rec?.items as unknown[])
        : Array.isArray(rec?.data)
          ? (rec?.data as unknown[])
          : []
      const bound: BoundWechatAccount[] = []
      for (const item of items) {
        const row = asRecord(item)
        if (!row) continue
        const plat = String(row.platform || "").toLowerCase()
        if (plat !== "wechat_mp" && plat !== "wechat") continue
        const id = String(row.account_id ?? row.id ?? "").trim()
        if (!id) continue
        bound.push({
          id,
          userId: String(row.user_id ?? id).trim(),
          name: asString(row.name) ?? asString(row.original_name) ?? id,
          avatar: asString(row.avatar),
          note: asString(row.note),
          loginStatus: String(row.login_status || "unknown"),
          lastChecked: asString(row.last_checked),
        })
      }
      setAccounts(bound)
    } catch (error) {
      setAccounts([])
      setAccountsError(error instanceof Error ? error.message : String(error))
    } finally {
      setAccountsLoading(false)
    }
  }, [])

  const loadArticles = useCallback(async () => {
    setArticlesLoading(true)
    setArticlesError(null)
    try {
      const response = await fetch("/api/analytics/videos?platform=wechat_mp&limit=100", { cache: "no-store" })
      const payload: unknown = await response.json().catch(() => null)
      if (!response.ok || !payload || asRecord(payload)?.success === false) {
        throw new Error(errorText(payload) || `文章缓存读取失败（HTTP ${response.status}）`)
      }
      const rawList = asRecord(payload)?.data
      const items = Array.isArray(rawList) ? rawList : []
      setArticles(
        items
          .map((entry, index) => normalizeArticle(entry, index))
          .filter((item): item is WechatArticle => Boolean(item))
      )
    } catch (error) {
      setArticles([])
      setArticlesError(error instanceof Error ? error.message : String(error))
    } finally {
      setArticlesLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAccounts()
    void loadArticles()
  }, [loadAccounts, loadArticles])

  const totals = useMemo(
    () => ({
      count: articles.length,
      reads: sumMetric(articles, "reads"),
      likes: sumMetric(articles, "likes"),
      shares: sumMetric(articles, "shares"),
    }),
    [articles]
  )

  const handleCollectOfficial = async (accountIds?: string[], label?: string) => {
    const key = accountIds?.length === 1 ? accountIds[0] : "__all__"
    setCollectingTarget(key)
    setCollectError(null)
    setCollectNotice(null)
    try {
      const response = await fetch("/api/v1/analytics/collect/wechat_mp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: "official",
          ...(accountIds && accountIds.length > 0 ? { account_ids: accountIds } : {}),
        }),
      })
      const payload: unknown = await response.json().catch(() => null)
      if (!response.ok || !payload || asRecord(payload)?.success === false) {
        throw new Error(errorText(payload) || `公众号官方后台采集失败（HTTP ${response.status}）`)
      }
      const msg =
        asString(asRecord(payload)?.message) ??
        `${label ? `「${label}」` : "已绑定公众号"}官方数据采集完成`
      setCollectNotice(msg)
      toast({ variant: "success", title: "公众号数据采集完成", description: msg })
      await Promise.all([loadAccounts(), loadArticles()])
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      setCollectError(message)
      toast({ variant: "destructive", title: "采集失败", description: message })
    } finally {
      setCollectingTarget(null)
    }
  }

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <PageHeader
        eyebrow="PRISM / WECHAT MP"
        title="公众号数据"
        icon={<Image src="/wechatMp.svg" alt="公众号" width={20} height={20} className="object-contain" />}
        description="直接使用已登录的公众号 / 服务号 Cookie 从微信公众平台官方后台采集文章与阅读互动数据（无需 TikHub）"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              className="h-8 border-border/70 bg-black px-2.5 text-xs hover:bg-accent/50"
              onClick={() => {
                void loadAccounts()
                void loadArticles()
              }}
              disabled={accountsLoading || articlesLoading}
            >
              <RefreshCw className={cn("mr-1.5 h-3.5 w-3.5", (accountsLoading || articlesLoading) && "animate-spin")} />
              刷新
            </Button>
            <Button variant="outline" className="h-8 border-border/70 bg-black px-2.5 text-xs hover:bg-accent/50" asChild>
              <Link href="/official-data/wechat">
                <Landmark className="mr-1.5 h-3.5 w-3.5" />
                官方创作者中心
              </Link>
            </Button>
            <Button
              className="h-8 px-3 text-xs"
              onClick={() => void handleCollectOfficial()}
              disabled={collectingTarget !== null || accounts.length === 0}
            >
              {collectingTarget === "__all__" ? (
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="mr-1.5 h-3.5 w-3.5" />
              )}
              {collectingTarget === "__all__" ? "采集中…" : "采集已绑定公众号"}
            </Button>
          </div>
        }
      />

      {/* 顶部汇总卡 */}
      <div className="grid grid-cols-1 gap-px border border-border/60 bg-border/60 sm:grid-cols-4">
        {[
          { label: "已绑定公众号", value: String(accounts.length), hint: "来自当前工作区账号管理" },
          { label: "文章总数", value: String(totals.count), hint: "已同步至图文数据缓存" },
          { label: "总阅读", value: formatMetric(totals.reads), hint: "官方后台图文阅读统计" },
          { label: "总点赞", value: formatMetric(totals.likes), hint: "官方后台点赞 / 在看统计" },
        ].map((item) => (
          <Card key={item.label} className="border-0 bg-card/30">
            <CardHeader className="flex flex-row items-center justify-between space-y-0 p-3 pb-1">
              <CardTitle className="text-xs font-medium text-muted-foreground">{item.label}</CardTitle>
            </CardHeader>
            <CardContent className="p-3 pt-0">
              <div className="text-xl font-bold text-foreground">{item.value}</div>
              <p className="mt-0.5 text-[10px] text-foreground/40">{item.hint}</p>
            </CardContent>
          </Card>
        ))}
      </div>

      {/* 已绑定公众号 / 服务号 */}
      <PageSection
        title="已绑定公众号 / 服务号"
        description="使用「账号管理」扫码保存的 mp.weixin.qq.com 登录态直接拉取已发布文章与互动数据"
        actions={
          <Button variant="outline" size="sm" className="h-8 border-border/70 bg-black px-2.5 text-xs hover:bg-accent/50" asChild>
            <Link href="/account">
              <UserPlus className="mr-1.5 h-3.5 w-3.5" />
              绑定 / 管理公众号
            </Link>
          </Button>
        }
      >
        {collectError && (
          <div role="alert" className="mb-3 rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs leading-5 text-destructive">
            采集失败：{collectError}
          </div>
        )}
        {collectNotice && (
          <div role="status" className="mb-3 flex items-center gap-2 rounded border border-border bg-accent/40 px-3 py-2 text-xs leading-5 text-foreground">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
            <span>{collectNotice}</span>
          </div>
        )}

        {accountsError ? (
          <div role="alert" className="rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs leading-5 text-destructive">
            账号列表读取失败：{accountsError}
          </div>
        ) : accountsLoading ? (
          <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在加载已绑定公众号…
          </div>
        ) : accounts.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 py-10 text-center">
            <Image src="/wechatMp.svg" alt="公众号" width={36} height={36} className="opacity-80" />
            <div className="space-y-1">
              <p className="text-sm text-foreground/90">当前工作区尚未绑定公众号或服务号</p>
              <p className="text-xs text-muted-foreground">
                前往「账号管理」点击添加账号并扫码登录微信公众平台，即可直接采集官方文章数据
              </p>
            </div>
            <Button size="sm" asChild>
              <Link href="/account">
                <UserPlus className="mr-1.5 h-3.5 w-3.5" />
                前往账号管理绑定
              </Link>
            </Button>
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="border-border/60 hover:bg-transparent">
                <TableHead>公众号</TableHead>
                <TableHead>原始 ID</TableHead>
                <TableHead>类型</TableHead>
                <TableHead>登录状态</TableHead>
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {accounts.map((acc) => {
                const isCollecting = collectingTarget === acc.id || collectingTarget === "__all__"
                return (
                  <TableRow key={acc.id} className="border-border/50">
                    <TableCell>
                      <div className="flex items-center gap-2.5">
                        {acc.avatar ? (
                          <img
                            src={acc.avatar}
                            alt=""
                            referrerPolicy="no-referrer"
                            className="h-7 w-7 rounded-full border border-border/70 object-cover"
                          />
                        ) : (
                          <Image src="/wechatMp.svg" alt="" width={24} height={24} className="shrink-0" />
                        )}
                        <span className="truncate text-xs font-medium text-foreground/90">{acc.name}</span>
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-[11px] text-foreground/60">{acc.userId}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className="border-border/70 text-[10px]">
                        {accountTypeLabel(acc.note)}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-[11px] text-foreground/70">
                      {acc.loginStatus === "logged_in" ? "在线" : acc.loginStatus === "expired" ? "需重新登录" : "待检测"}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 border-border/70 bg-black px-2.5 text-[11px] hover:bg-accent/60"
                        disabled={collectingTarget !== null}
                        onClick={() => void handleCollectOfficial([acc.id], acc.name)}
                      >
                        {isCollecting ? (
                          <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                        ) : (
                          <Play className="mr-1 h-3 w-3" />
                        )}
                        采集数据
                      </Button>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </PageSection>

      {/* 文章列表 */}
      <PageSection
        title="文章数据"
        description="已采集的公众号图文列表（platform=wechat_mp），与官方创作者中心数据同步"
        actions={
          <div className="flex items-center gap-2">
            <Badge variant="outline" className="border-border/70 text-[10px]">
              共 {articles.length} 篇
            </Badge>
            <Button
              variant="outline"
              size="sm"
              className="h-8 border-border/70 bg-black px-2.5 text-xs hover:bg-accent/50"
              onClick={() => void loadArticles()}
              disabled={articlesLoading}
            >
              {articlesLoading ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="mr-1.5 h-3.5 w-3.5" />}
              刷新文章
            </Button>
          </div>
        }
      >
        {articlesError ? (
          <div role="alert" className="rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs leading-5 text-destructive">
            文章缓存读取失败：{articlesError}
          </div>
        ) : articlesLoading ? (
          <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在加载文章数据…
          </div>
        ) : articles.length === 0 ? (
          <div className="py-10 text-center text-sm text-muted-foreground">
            暂无公众号文章数据，绑定公众号后点击上方「采集已绑定公众号」即可同步。
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="border-border/60 hover:bg-transparent">
                <TableHead className="min-w-[260px]">标题</TableHead>
                <TableHead>发布时间</TableHead>
                <TableHead className="text-right">阅读</TableHead>
                <TableHead className="text-right">点赞</TableHead>
                <TableHead className="text-right">评论</TableHead>
                <TableHead className="text-right">分享</TableHead>
                <TableHead className="text-right">收藏</TableHead>
                <TableHead className="text-right">原文链接</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {articles.map((article) => (
                <TableRow key={article.key} className="border-border/50">
                  <TableCell>
                    <div className="flex items-center gap-2">
                      {article.cover ? (
                        <img
                          src={article.cover}
                          alt=""
                          referrerPolicy="no-referrer"
                          className="h-10 w-10 shrink-0 rounded border border-border/70 object-cover"
                        />
                      ) : (
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded border border-border/70 bg-black">
                          <Image src="/wechatMp.svg" alt="" width={18} height={18} />
                        </div>
                      )}
                      <div className="min-w-0">
                        <p className="line-clamp-2 break-words text-xs text-foreground/90">{article.title}</p>
                        {article.nickname && (
                          <p className="mt-0.5 truncate text-[10px] text-foreground/40">{article.nickname}</p>
                        )}
                      </div>
                    </div>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-[11px] text-foreground/60">
                    {formatTime(article.publish)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-[11px] text-foreground/80">
                    {formatMetric(article.reads)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-[11px] text-foreground/80">
                    {formatMetric(article.likes)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-[11px] text-foreground/80">
                    {formatMetric(article.comments)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-[11px] text-foreground/80">
                    {formatMetric(article.shares)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-[11px] text-foreground/80">
                    {formatMetric(article.collects)}
                  </TableCell>
                  <TableCell className="text-right">
                    {article.url ? (
                      <a
                        href={article.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] text-foreground/60 underline-offset-4 hover:text-foreground hover:underline"
                      >
                        原文
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : (
                      <span className="text-[11px] text-foreground/30">-</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </PageSection>
    </div>
  )
}
