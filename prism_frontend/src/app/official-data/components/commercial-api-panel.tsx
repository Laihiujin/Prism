"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import Link from "next/link"
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  ExternalLink,
  FileJson,
  History,
  Loader2,
  RefreshCw,
  Trash2,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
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
import { cn } from "@/lib/utils"

type OfficialAction = {
  key: string
  label: string
  method: string
  path: string
  required_params: string[]
}

type OfficialPlatform = {
  key: string
  label: string
  description: string
  actions: OfficialAction[]
}

type QueryResult = {
  platform: string
  action: string
  items: unknown[]
  count: number
  raw: unknown
  snapshotId: string | number | null
  persisted: boolean
  elapsedMs: number | null
}

type HistoryItem = {
  id: string | number
  platform: string
  action: string
  paramsSummary: string
  itemCount: number | null
  createdAt: string
}

type SnapshotDetail = {
  id: string | number | null
  platform: string
  action: string
  params: unknown
  itemCount: number | null
  createdAt: string
  payload: unknown
}

const PARAM_HINTS: Record<string, string> = {
  keyword: "关键词，例如 智能门锁",
  keyword_list: "多个关键词用英文逗号分隔",
  start_date: "开始日期",
  end_date: "结束日期",
  o_author_id: "星图作者 ID",
  code: "榜单类型 code",
  qualifier: "榜单限定 qualifier",
  version: "榜单版本 version",
  period: "榜单周期 period",
  date: "榜单日期，例如 2026-12-01",
  uid: "抖音 uid",
  page_num: "页码，从 1 开始",
  page_size: "每页条数，例如 20",
  column: "蒲公英栏目 column",
  sort: "排序字段",
  search_type: "搜索类型",
  user_id: "蒲公英博主 user_id",
  biz_type: "内容广场 biz_type",
  search_word: "搜索词",
  nickname_or_mids: "UP 主昵称或 mid，多个用逗号分隔",
  main_search: "UP 主搜索关键词",
  upper_mid: "UP 主 mid",
  mid: "UP 主 mid",
}

const PLATFORM_LABELS: Record<string, string> = {
  douyin_juliang: "抖音巨量（巨量算数）",
  xingtu: "抖音星图",
  xiaohongshu_pgy: "小红书蒲公英",
  bilibili_huahuo: "B站花火",
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function errorText(value: unknown): string {
  if (typeof value === "string") return value.trim()
  if (Array.isArray(value)) return value.map(errorText).filter(Boolean).join("；")
  const rec = asRecord(value)
  if (rec) {
    return (
      errorText(rec.error) ||
      errorText(rec.detail) ||
      errorText(rec.message) ||
      errorText(rec.msg) ||
      JSON.stringify(value).slice(0, 400)
    )
  }
  return ""
}

function requiredParamGroups(action: OfficialAction): string[][] {
  const groups: string[][] = []
  for (const item of action.required_params) {
    const candidates = item
      .split(/\s*或\s*/)
      .map((part) => part.trim())
      .filter(Boolean)
    if (candidates.length > 0) groups.push(candidates)
  }
  return groups
}

function readField(item: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const val = item[key]
    if (val === null || val === undefined || val === "") continue
    if (typeof val === "object") {
      const nested = asRecord(val)
      if (nested) {
        const inner = nested.name ?? nested.nickname ?? nested.title ?? nested.value
        if (inner !== null && inner !== undefined && inner !== "") return String(inner)
      }
      continue
    }
    return String(val)
  }
  return ""
}

export function CommercialApiPanel() {
  const { toast } = useToast()

  const [healthLoading, setHealthLoading] = useState(true)
  const [healthConfigured, setHealthConfigured] = useState<boolean | null>(null)
  const [healthPlatforms, setHealthPlatforms] = useState<string[]>([])
  const [healthError, setHealthError] = useState<string | null>(null)

  const [catalogLoading, setCatalogLoading] = useState(true)
  const [platforms, setPlatforms] = useState<OfficialPlatform[]>([])
  const [activePlatform, setActivePlatform] = useState("")
  const [actionByPlatform, setActionByPlatform] = useState<Record<string, string>>({})
  const [paramValues, setParamValues] = useState<Record<string, string>>({})

  const [querying, setQuerying] = useState(false)
  const [queryError, setQueryError] = useState<string | null>(null)
  const [queryResult, setQueryResult] = useState<QueryResult | null>(null)

  const [historyLoading, setHistoryLoading] = useState(true)
  const [historyItems, setHistoryItems] = useState<HistoryItem[]>([])
  const [historyPlatform, setHistoryPlatform] = useState("all")

  const [jsonSheet, setJsonSheet] = useState<{ open: boolean; title: string; json: string }>({
    open: false,
    title: "",
    json: "",
  })
  const [snapshotOpen, setSnapshotOpen] = useState(false)
  const [snapshotLoading, setSnapshotLoading] = useState(false)
  const [snapshot, setSnapshot] = useState<SnapshotDetail | null>(null)

  const loadAll = useCallback(async (platformFilter = "all") => {
    setHealthLoading(true)
    setCatalogLoading(true)
    setHistoryLoading(true)
    try {
      const [hRes, cRes, histRes] = await Promise.all([
        fetch("/api/v1/official-data/health", { cache: "no-store" }),
        fetch("/api/v1/official-data/catalog", { cache: "no-store" }),
        fetch(
          `/api/v1/official-data/history?limit=30${platformFilter !== "all" ? `&platform=${encodeURIComponent(platformFilter)}` : ""}`,
          { cache: "no-store" }
        ),
      ])

      const hPayload = await hRes.json().catch(() => null)
      if (!hRes.ok) {
        setHealthError(errorText(hPayload) || `HTTP ${hRes.status}`)
        setHealthConfigured(null)
      } else {
        const d = asRecord(asRecord(hPayload)?.data)
        setHealthConfigured(d?.configured === true)
        setHealthPlatforms(Array.isArray(d?.platforms) ? d.platforms.map(String) : [])
        setHealthError(null)
      }

      const cPayload = await cRes.json().catch(() => null)
      const rawPlatforms = asRecord(asRecord(cPayload)?.data)?.platforms
      if (Array.isArray(rawPlatforms) && rawPlatforms.length > 0) {
        const parsed = rawPlatforms as OfficialPlatform[]
        setPlatforms(parsed)
        setActivePlatform((prev) => prev || parsed[0].key)
      }

      const histPayload = await histRes.json().catch(() => null)
      const rawHist = asRecord(asRecord(histPayload)?.data)?.items
      setHistoryItems(
        Array.isArray(rawHist)
          ? rawHist.map((entry, idx) => {
              const rec = asRecord(entry) || {}
              return {
                id: (rec.id as string | number) ?? idx,
                platform: String(rec.platform || ""),
                action: String(rec.action || ""),
                paramsSummary: String(rec.params_summary || ""),
                itemCount: Number.isFinite(Number(rec.item_count)) ? Number(rec.item_count) : null,
                createdAt: String(rec.created_at || ""),
              }
            })
          : []
      )
    } finally {
      setHealthLoading(false)
      setCatalogLoading(false)
      setHistoryLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll("all")
  }, [loadAll])

  const activeSpec = useMemo(
    () => platforms.find((p) => p.key === activePlatform) ?? platforms[0] ?? null,
    [platforms, activePlatform]
  )
  const activeActionKey = activeSpec
    ? actionByPlatform[activeSpec.key] || activeSpec.actions[0]?.key || ""
    : ""
  const activeAction = activeSpec?.actions.find((a) => a.key === activeActionKey) ?? null
  const paramGroups = activeAction ? requiredParamGroups(activeAction) : []

  const paramValueOf = (param: string) =>
    paramValues[`${activeSpec?.key || ""}.${activeActionKey}.${param}`] || ""

  const runQuery = async (persist: boolean) => {
    if (!activeSpec || !activeAction) return
    setQueryError(null)
    setQueryResult(null)

    const missing = paramGroups.filter((group) => !group.some((p) => paramValueOf(p).trim()))
    if (missing.length > 0) {
      const msg = `请填写必填参数：${missing.map((g) => g.join(" 或 ")).join("、")}`
      setQueryError(msg)
      toast({ variant: "destructive", title: "参数不完整", description: msg })
      return
    }
    const params: Record<string, string> = {}
    for (const group of paramGroups) {
      for (const p of group) {
        const val = paramValueOf(p).trim()
        if (val) params[p] = val
      }
    }

    setQuerying(true)
    try {
      const res = await fetch("/api/v1/official-data/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          platform: activeSpec.key,
          action: activeAction.key,
          params,
          persist,
        }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload || asRecord(payload)?.success === false) {
        throw new Error(errorText(payload) || `HTTP ${res.status}`)
      }
      const data = asRecord(asRecord(payload)?.data) || {}
      const items = Array.isArray(data.items) ? data.items : []
      const count = Number.isFinite(Number(data.count)) ? Number(data.count) : items.length
      setQueryResult({
        platform: String(data.platform || activeSpec.key),
        action: String(data.action || activeAction.key),
        items,
        count,
        raw: data.raw,
        snapshotId: (data.snapshot_id as string | number | null) ?? null,
        persisted: data.persisted === true,
        elapsedMs: Number.isFinite(Number(data.elapsed_ms)) ? Number(data.elapsed_ms) : null,
      })
      toast({ title: persist ? "回收完成" : "查询完成", description: `返回 ${count} 条` })
      if (persist) void loadAll(historyPlatform)
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      setQueryError(msg)
      toast({ variant: "destructive", title: "查询失败", description: msg })
    } finally {
      setQuerying(false)
    }
  }

  const openSnapshot = async (id: string | number) => {
    setSnapshotOpen(true)
    setSnapshotLoading(true)
    setSnapshot(null)
    try {
      const res = await fetch(`/api/v1/official-data/history/${encodeURIComponent(String(id))}`, { cache: "no-store" })
      const payload = await res.json().catch(() => null)
      if (!res.ok || asRecord(payload)?.success === false) {
        throw new Error(errorText(payload) || `HTTP ${res.status}`)
      }
      const d = asRecord(asRecord(payload)?.data) || {}
      setSnapshot({
        id: (d.id as string | number) ?? id,
        platform: String(d.platform || ""),
        action: String(d.action || ""),
        params: d.params,
        itemCount: Number.isFinite(Number(d.item_count)) ? Number(d.item_count) : null,
        createdAt: String(d.created_at || ""),
        payload: d.payload,
      })
    } catch (err) {
      setSnapshotOpen(false)
      toast({ variant: "destructive", title: "快照读取失败", description: String(err) })
    } finally {
      setSnapshotLoading(false)
    }
  }

  return (
    <div className="space-y-4">
      {/* TikHub Status Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 border border-border bg-card px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Database className="h-4 w-4 text-foreground/70" />
          {healthLoading ? (
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              正在检查 TikHub 接口状态…
            </span>
          ) : healthError ? (
            <span className="inline-flex items-center gap-1.5 text-foreground/85">
              <AlertTriangle className="h-3.5 w-3.5" />
              状态检查失败：{healthError}
            </span>
          ) : healthConfigured ? (
            <>
              <Badge variant="outline" className="border-border bg-black text-foreground">
                <CheckCircle2 className="mr-1 h-3 w-3" />
                TikHub 已配置
              </Badge>
              <span className="text-muted-foreground">
                可用商业平台：{healthPlatforms.map((k) => PLATFORM_LABELS[k] || k).join(" · ")}
              </span>
            </>
          ) : (
            <span className="inline-flex items-center gap-2 text-muted-foreground">
              <AlertTriangle className="h-3.5 w-3.5 text-foreground" />
              TikHub API Key 未配置；公开商业接口数据有限，自营账号深度指标请优先使用创作者中心爬虫。
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void loadAll(historyPlatform)}
            className="h-7 border-border bg-black text-xs hover:border-border hover:bg-accent"
          >
            <RefreshCw className="mr-1.5 h-3 w-3" />
            刷新
          </Button>
          <Button asChild variant="outline" size="sm" className="h-7 border-border bg-black text-xs hover:border-border hover:bg-accent">
            <Link href="/settings">
              配置 Key
              <ExternalLink className="ml-1.5 h-3 w-3" />
            </Link>
          </Button>
        </div>
      </div>

      {/* Query Workbench */}
      <section className="border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div>
            <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
              商业官方数据查询（巨量算数 · 星图 · 蒲公英 · 花火）
            </h2>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              用于达人/竞品/热点词等外部商业数据补充；查询会实时消耗 TikHub 额度，可持久化为快照
            </p>
          </div>
        </div>

        <div className="space-y-4 p-4">
          {catalogLoading ? (
            <div className="py-12 text-center text-xs text-muted-foreground">加载接口目录中…</div>
          ) : (
            <>
              <div className="flex flex-wrap gap-1 border-b border-border pb-3">
                {platforms.map((p) => (
                  <button
                    key={p.key}
                    type="button"
                    onClick={() => {
                      setActivePlatform(p.key)
                      setQueryError(null)
                    }}
                    className={cn(
                      "border border-border px-3 py-1.5 text-xs transition-colors",
                      activeSpec?.key === p.key
                        ? "bg-primary font-medium text-black hover:bg-primary hover:text-black"
                        : "bg-black text-foreground/75 hover:bg-accent hover:text-foreground"
                    )}
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              {activeSpec && (
                <div className="space-y-4">
                  <p className="text-xs text-muted-foreground">{activeSpec.description}</p>
                  <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
                    <div className="space-y-2">
                      <Label className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                        查询动作
                      </Label>
                      <Select
                        value={activeActionKey}
                        onValueChange={(v) => setActionByPlatform((prev) => ({ ...prev, [activeSpec.key]: v }))}
                      >
                        <SelectTrigger className="h-8 border-border bg-black text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent className="border-border bg-black text-foreground">
                          {activeSpec.actions.map((a) => (
                            <SelectItem key={a.key} value={a.key} className="text-xs">
                              {a.label} ({a.method})
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      {activeAction && (
                        <p className="break-all font-terminal text-[10px] text-muted-foreground">
                          {activeAction.method} {activeAction.path}
                        </p>
                      )}
                    </div>

                    <div className="space-y-2">
                      <Label className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                        必填参数
                      </Label>
                      {paramGroups.length === 0 ? (
                        <div className="border border-dashed border-border bg-black/50 px-3 py-2.5 text-xs text-muted-foreground">
                          该动作无需参数，可直接查询。
                        </div>
                      ) : (
                        <div className="grid gap-3 sm:grid-cols-2">
                          {paramGroups.map((group) =>
                            group.map((param) => (
                              <div key={param} className="space-y-1">
                                <Label className="font-terminal text-[10px] text-foreground/80">
                                  {param} {group.length > 1 ? "(二选一)" : "*"}
                                </Label>
                                <Input
                                  type={/(^|_)date$/i.test(param) ? "date" : "text"}
                                  value={paramValueOf(param)}
                                  placeholder={PARAM_HINTS[param] || `请输入 ${param}`}
                                  onChange={(e) =>
                                    setParamValues((prev) => ({
                                      ...prev,
                                      [`${activeSpec.key}.${activeActionKey}.${param}`]: e.target.value,
                                    }))
                                  }
                                  className="h-8 border-border bg-black text-xs"
                                />
                              </div>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  </div>

                  {queryError && (
                    <div className="border border-border bg-black px-3 py-2 text-xs text-foreground">
                      {queryError}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                    <Button
                      size="sm"
                      disabled={querying || healthConfigured === false}
                      onClick={() => void runQuery(true)}
                      className="h-8 bg-primary text-xs font-medium text-black"
                    >
                      {querying && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
                      回收数据并保存快照
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={querying || healthConfigured === false}
                      onClick={() => void runQuery(false)}
                      className="h-8 border-border bg-black text-xs hover:border-border hover:bg-accent"
                    >
                      仅查询（不保存）
                    </Button>
                    {queryResult && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          setJsonSheet({
                            open: true,
                            title: `${queryResult.platform} · ${queryResult.action} 原始 JSON`,
                            json: JSON.stringify(queryResult.raw, null, 2),
                          })
                        }
                        className="ml-auto h-8 border-border bg-black text-xs hover:border-border hover:bg-accent"
                      >
                        <FileJson className="mr-1.5 h-3.5 w-3.5" />
                        查看原始 JSON ({queryResult.count} 条)
                      </Button>
                    )}
                  </div>

                  {queryResult && queryResult.items.length > 0 && (
                    <div className="overflow-x-auto border border-border">
                      <Table>
                        <TableHeader className="bg-black">
                          <TableRow className="h-8 border-border hover:bg-transparent">
                            <TableHead className="font-terminal text-[10px] text-muted-foreground">#</TableHead>
                            <TableHead className="font-terminal text-[10px] text-muted-foreground">名称 / 词条</TableHead>
                            <TableHead className="font-terminal text-[10px] text-muted-foreground">标识 ID</TableHead>
                            <TableHead className="font-terminal text-[10px] text-muted-foreground">热度 / 粉丝</TableHead>
                            <TableHead className="text-right font-terminal text-[10px] text-muted-foreground">JSON</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {queryResult.items.slice(0, 30).map((raw, i) => {
                            const rec = asRecord(raw) || {}
                            return (
                              <TableRow key={i} className="border-border/70">
                                <TableCell className="font-terminal text-[10px] text-muted-foreground">{i + 1}</TableCell>
                                <TableCell className="text-xs">
                                  {readField(rec, ["nickname", "name", "title", "word", "keyword"]) || "—"}
                                </TableCell>
                                <TableCell className="font-terminal text-[11px] text-muted-foreground">
                                  {readField(rec, ["uid", "user_id", "id", "mid", "o_author_id"]) || "—"}
                                </TableCell>
                                <TableCell className="font-terminal text-[11px]">
                                  {readField(rec, ["hot_value", "score", "fans", "follower_count", "rank"]) || "—"}
                                </TableCell>
                                <TableCell className="text-right">
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() =>
                                      setJsonSheet({
                                        open: true,
                                        title: `条目 #${i + 1}`,
                                        json: JSON.stringify(raw, null, 2),
                                      })
                                    }
                                    className="h-6 px-2 text-[10px]"
                                  >
                                    查看
                                  </Button>
                                </TableCell>
                              </TableRow>
                            )
                          })}
                        </TableBody>
                      </Table>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </section>

      {/* Snapshot History */}
      <section className="border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-foreground/70" />
            <div>
              <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
                商业接口回收快照
              </h2>
              <p className="mt-0.5 text-[11px] text-muted-foreground">
                仅展示当前工作区已保存的真实查询快照
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Select
              value={historyPlatform}
              onValueChange={(v) => {
                setHistoryPlatform(v)
                void loadAll(v)
              }}
            >
              <SelectTrigger className="h-7 w-40 border-border bg-black text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="border-border bg-black text-foreground">
                <SelectItem value="all" className="text-xs">全部商业平台</SelectItem>
                {Object.entries(PLATFORM_LABELS).map(([k, label]) => (
                  <SelectItem key={k} value={k} className="text-xs">{label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              size="sm"
              className="h-7 border-border bg-black px-2.5 text-xs text-muted-foreground hover:text-destructive"
              disabled={historyItems.length === 0}
              onClick={async () => {
                if (!window.confirm("确定清空当前筛选范围的商业接口快照吗？")) return
                const q = historyPlatform !== "all" ? `?platform=${encodeURIComponent(historyPlatform)}` : ""
                const res = await fetch(`/api/v1/official-data/history${q}`, { method: "DELETE" })
                if (res.ok) {
                  toast({ title: "商业快照已清空" })
                  await loadAll(historyPlatform)
                }
              }}
            >
              <Trash2 className="mr-1 h-3 w-3" />
              清空快照
            </Button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <Table>
            <TableHeader className="bg-black">
              <TableRow className="h-8 border-border hover:bg-transparent">
                <TableHead className="font-terminal text-[10px] text-muted-foreground">时间</TableHead>
                <TableHead className="font-terminal text-[10px] text-muted-foreground">平台</TableHead>
                <TableHead className="font-terminal text-[10px] text-muted-foreground">动作</TableHead>
                <TableHead className="font-terminal text-[10px] text-muted-foreground">参数</TableHead>
                <TableHead className="text-right font-terminal text-[10px] text-muted-foreground">条数</TableHead>
                <TableHead className="text-right font-terminal text-[10px] text-muted-foreground">快照</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {historyLoading ? (
                <TableRow className="border-border hover:bg-transparent">
                  <TableCell colSpan={6} className="h-20 text-center text-xs text-muted-foreground">
                    读取回收快照中…
                  </TableCell>
                </TableRow>
              ) : historyItems.length === 0 ? (
                <TableRow className="border-border hover:bg-transparent">
                  <TableCell colSpan={6} className="h-20 text-center text-xs text-muted-foreground">
                    暂无商业接口回收快照。
                  </TableCell>
                </TableRow>
              ) : (
                historyItems.map((item) => (
                  <TableRow key={item.id} className="border-border/70">
                    <TableCell className="font-terminal text-[11px] text-muted-foreground">{item.createdAt}</TableCell>
                    <TableCell className="text-xs">{PLATFORM_LABELS[item.platform] || item.platform}</TableCell>
                    <TableCell className="font-terminal text-xs">{item.action}</TableCell>
                    <TableCell className="max-w-[240px] truncate font-terminal text-[11px] text-muted-foreground">
                      {item.paramsSummary || "—"}
                    </TableCell>
                    <TableCell className="text-right font-terminal text-xs tabular-nums">{item.itemCount ?? 0}</TableCell>
                    <TableCell className="text-right">
                      <div className="inline-flex items-center gap-1">
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => void openSnapshot(item.id)}
                          className="h-6 border-border bg-black px-2 text-[10px] hover:border-border hover:bg-accent"
                        >
                          查看
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          title="删除快照"
                          className="h-6 w-6 text-muted-foreground hover:text-destructive"
                          onClick={async () => {
                            const res = await fetch(`/api/v1/official-data/history/${item.id}`, { method: "DELETE" })
                            if (res.ok) {
                              toast({ title: `快照 #${item.id} 已删除` })
                              await loadAll(historyPlatform)
                            }
                          }}
                        >
                          <Trash2 className="h-3 w-3" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      </section>

      {/* JSON Sheet */}
      <Sheet open={jsonSheet.open} onOpenChange={(open) => setJsonSheet((p) => ({ ...p, open }))}>
        <SheetContent side="right" className="w-[95vw] overflow-y-auto border-border bg-black text-foreground sm:w-[640px] sm:max-w-none">
          <SheetHeader className="border-b border-border pb-3 text-left">
            <SheetTitle>{jsonSheet.title}</SheetTitle>
            <SheetDescription className="text-xs text-muted-foreground">完整原始响应 JSON</SheetDescription>
          </SheetHeader>
          <pre className="mt-4 overflow-x-auto border border-border bg-card p-3 font-terminal text-[11px] text-foreground/90">
            {jsonSheet.json}
          </pre>
        </SheetContent>
      </Sheet>

      {/* Snapshot Sheet */}
      <Sheet open={snapshotOpen} onOpenChange={setSnapshotOpen}>
        <SheetContent side="right" className="w-[95vw] overflow-y-auto border-border bg-black text-foreground sm:w-[640px] sm:max-w-none">
          <SheetHeader className="border-b border-border pb-3 text-left">
            <SheetTitle>快照 #{snapshot?.id ?? ""}</SheetTitle>
            <SheetDescription className="font-terminal text-xs text-muted-foreground">
              {snapshot ? `${PLATFORM_LABELS[snapshot.platform] || snapshot.platform} · ${snapshot.action} · ${snapshot.createdAt}` : "读取中…"}
            </SheetDescription>
          </SheetHeader>
          {snapshotLoading ? (
            <div className="py-16 text-center text-xs text-muted-foreground">加载快照详情…</div>
          ) : snapshot ? (
            <pre className="mt-4 overflow-x-auto border border-border bg-card p-3 font-terminal text-[11px] text-foreground/90">
              {JSON.stringify(snapshot.payload, null, 2)}
            </pre>
          ) : null}
        </SheetContent>
      </Sheet>
    </div>
  )
}
