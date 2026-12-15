"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  CheckCircle2,
  KeyRound,
  Loader2,
  Play,
  QrCode,
  RefreshCw,
  Trash2,
  XCircle,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { useToast } from "@/components/ui/use-toast"

type CommercialAction = {
  key: string
  label: string
  required_params: string[]
}

type CommercialLoginInfo = {
  platform: string
  label: string
  login_url: string
  logged_in: boolean
  source: "dedicated" | "workspace_account" | "none"
  cookie_count: number
  updated_at: string | null
  active_session_id: string | null
  actions: CommercialAction[]
}

type CrawlResult = {
  platform: string
  action: string
  cookie_source: string
  items: Record<string, unknown>[]
  count: number
  elapsed_ms: number
  snapshot_id: number | null
}

type QrModalState = {
  open: boolean
  platform: string
  label: string
  loading: boolean
  sessionId: string | null
  qrImage: string | null
  status: string
  message: string
  remaining: number
  error: string | null
}

const SOURCE_LABELS: Record<string, string> = {
  dedicated: "在线 · 已扫码",
  workspace_account: "已复用主账号",
  none: "未登录",
}

const PARAM_PLACEHOLDERS: Record<string, string> = {
  keyword: "输入关键词，例如 智能门锁 / 护肤",
  user_id: "输入蒲公英博主 user_id",
  o_author_id: "输入星图达人 o_author_id",
}

export function CommercialBrowserPanel() {
  const { toast } = useToast()
  const [loading, setLoading] = useState(true)
  const [statuses, setStatuses] = useState<Record<string, CommercialLoginInfo>>({})
  const [cookiePlatform, setCookiePlatform] = useState<string | null>(null)
  const [cookieInput, setCookieInput] = useState("")
  const [savingCookie, setSavingCookie] = useState(false)

  const [qrModal, setQrModal] = useState<QrModalState>({
    open: false,
    platform: "",
    label: "",
    loading: false,
    sessionId: null,
    qrImage: null,
    status: "waiting",
    message: "",
    remaining: 180,
    error: null,
  })
  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const [selectedPlatform, setSelectedPlatform] = useState<string>("xiaohongshu_pgy")
  const [selectedAction, setSelectedAction] = useState<string>("content_square")
  const [paramValues, setParamValues] = useState<Record<string, string>>({})
  const [crawling, setCrawling] = useState(false)
  const [crawlError, setCrawlError] = useState<string | null>(null)
  const [crawlResult, setCrawlResult] = useState<CrawlResult | null>(null)

  const loadStatus = useCallback(async () => {
    setLoading(true)
    try {
      const res = await fetch("/api/v1/official-data/commercial/login/status", { cache: "no-store" })
      const payload = await res.json().catch(() => null)
      if (res.ok && payload?.data?.platforms) {
        setStatuses(payload.data.platforms)
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadStatus()
  }, [loadStatus])

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  useEffect(() => () => stopPolling(), [stopPolling])

  const closeQrModal = useCallback(
    async (cancelBackend = true) => {
      stopPolling()
      const sid = qrModal.sessionId
      setQrModal((prev) => ({ ...prev, open: false, sessionId: null, qrImage: null, loading: false }))
      if (cancelBackend && sid) {
        await fetch(`/api/v1/official-data/commercial/qrcode/${encodeURIComponent(sid)}`, {
          method: "DELETE",
        }).catch(() => null)
      }
    },
    [qrModal.sessionId, stopPolling]
  )

  const startQrLogin = useCallback(
    async (platform: string, label: string) => {
      stopPolling()
      setQrModal({
        open: true,
        platform,
        label,
        loading: true,
        sessionId: null,
        qrImage: null,
        status: "waiting",
        message: "正在加载官方登录二维码，请稍候…",
        remaining: 180,
        error: null,
      })

      try {
        const res = await fetch("/api/v1/official-data/commercial/qrcode/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform }),
        })
        const payload = await res.json().catch(() => null)
        if (!res.ok || !payload?.success) {
          throw new Error(payload?.error || `获取二维码失败（HTTP ${res.status}）`)
        }
        const d = payload.data
        const sid: string = d.session_id
        setQrModal({
          open: true,
          platform,
          label: d.label || label,
          loading: false,
          sessionId: sid,
          qrImage: d.qr_image,
          status: d.status || "waiting",
          message: d.message || "请使用手机 App 扫码登录",
          remaining: d.expires_in ?? 180,
          error: null,
        })

        pollTimerRef.current = setInterval(async () => {
          try {
            const pRes = await fetch(
              `/api/v1/official-data/commercial/qrcode/status/${encodeURIComponent(sid)}`,
              { cache: "no-store" }
            )
            const pJson = await pRes.json().catch(() => null)
            const pd = pJson?.data
            if (!pd) return

            if (pd.status === "confirmed") {
              stopPolling()
              setQrModal((prev) => ({
                ...prev,
                status: "confirmed",
                message: pd.message || "扫码登录成功",
              }))
              toast({
                title: `${label} 登录成功`,
                description: `已自动保存 ${pd.cookie_count ?? 0} 条登录态`,
              })
              await loadStatus()
              setTimeout(() => {
                setQrModal((prev) => ({ ...prev, open: false, sessionId: null }))
              }, 800)
            } else if (pd.status === "expired" || pd.status === "failed") {
              stopPolling()
              setQrModal((prev) => ({
                ...prev,
                status: pd.status,
                error: pd.message || "二维码已失效，请点击刷新重试",
              }))
            } else {
              setQrModal((prev) => ({
                ...prev,
                status: pd.status || prev.status,
                message: pd.message || prev.message,
                remaining: pd.remaining_seconds ?? prev.remaining,
              }))
            }
          } catch {
            // 忽略偶发轮询抖动
          }
        }, 2000)
      } catch (err) {
        setQrModal((prev) => ({
          ...prev,
          loading: false,
          status: "failed",
          error: err instanceof Error ? err.message : String(err),
        }))
      }
    },
    [loadStatus, stopPolling, toast]
  )

  const currentInfo = statuses[selectedPlatform]
  const currentAction = useMemo(
    () => currentInfo?.actions?.find((a) => a.key === selectedAction) ?? currentInfo?.actions?.[0],
    [currentInfo, selectedAction]
  )

  useEffect(() => {
    if (currentInfo?.actions?.length && !currentInfo.actions.some((a) => a.key === selectedAction)) {
      setSelectedAction(currentInfo.actions[0].key)
    }
  }, [currentInfo, selectedAction])

  const handleSaveCookie = async () => {
    if (!cookiePlatform || !cookieInput.trim()) return
    setSavingCookie(true)
    try {
      const res = await fetch("/api/v1/official-data/commercial/login/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ platform: cookiePlatform, cookie_text: cookieInput }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(payload?.error || "保存失败")
      }
      toast({
        title: "登录态已保存",
        description: `已写入 ${payload.data?.cookie_count ?? 0} 条 Cookie`,
      })
      setCookiePlatform(null)
      setCookieInput("")
      await loadStatus()
    } catch (err) {
      toast({
        title: "保存失败",
        description: err instanceof Error ? err.message : String(err),
        variant: "destructive",
      })
    } finally {
      setSavingCookie(false)
    }
  }

  const handleClearCookie = async (platform: string) => {
    const res = await fetch(`/api/v1/official-data/commercial/login/${encodeURIComponent(platform)}`, {
      method: "DELETE",
    })
    if (res.ok) {
      toast({ title: "已清除商业账号登录态" })
      await loadStatus()
    }
  }

  const handleCrawl = async () => {
    if (!currentAction) return
    setCrawling(true)
    setCrawlError(null)
    try {
      const res = await fetch("/api/v1/official-data/commercial/crawl", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          platform: selectedPlatform,
          action: currentAction.key,
          params: paramValues,
          persist: true,
        }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(payload?.error || `直采失败（HTTP ${res.status}）`)
      }
      setCrawlResult(payload.data)
      toast({
        title: "直采完成",
        description: `共获取 ${payload.data?.count ?? 0} 条记录，已保存快照`,
      })
    } catch (err) {
      setCrawlError(err instanceof Error ? err.message : String(err))
    } finally {
      setCrawling(false)
    }
  }

  const platformList = Object.values(statuses)

  return (
    <div className="space-y-4">
      {/* 商业账号扫码登录（独立于顶部账号管理，仅用于官方数据中台） */}
      <div className="grid gap-3 md:grid-cols-2">
        {loading && platformList.length === 0 ? (
          <div className="col-span-2 flex items-center justify-center rounded-xl border border-border bg-card/50 py-10 text-sm text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在检测商业账号登录状态…
          </div>
        ) : (
          platformList.map((info) => (
            <div
              key={info.platform}
              className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-card/60 p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-foreground">{info.label}</span>
                    <Badge variant={info.logged_in ? "default" : "secondary"} className="text-xs">
                      {info.logged_in ? (
                        <CheckCircle2 className="mr-1 h-3 w-3" />
                      ) : (
                        <XCircle className="mr-1 h-3 w-3" />
                      )}
                      {SOURCE_LABELS[info.source] || info.source}
                    </Badge>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {info.logged_in
                      ? `已保存商业登录态${info.updated_at ? ` · 更新于 ${info.updated_at}` : ""}`
                      : "独立于账号管理，直接在当前页扫码登录即可直采商业数据"}
                  </p>
                </div>
                <Button variant="ghost" size="icon" onClick={() => void loadStatus()} title="刷新状态">
                  <RefreshCw className="h-3.5 w-3.5" />
                </Button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  onClick={() => void startQrLogin(info.platform, info.label)}
                >
                  <QrCode className="mr-1.5 h-3.5 w-3.5" />
                  {info.logged_in ? "重新扫码登录" : "扫码登录"}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setCookiePlatform(info.platform)
                    setCookieInput("")
                  }}
                >
                  <KeyRound className="mr-1.5 h-3.5 w-3.5" />
                  导入 Cookie
                </Button>
                {info.source === "dedicated" && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-muted-foreground hover:text-destructive"
                    onClick={() => void handleClearCookie(info.platform)}
                  >
                    <Trash2 className="mr-1 h-3.5 w-3.5" />
                    退出登录
                  </Button>
                )}
              </div>
            </div>
          ))
        )}
      </div>

      {/* 网页内扫码登录弹窗 */}
      <Dialog
        open={qrModal.open}
        onOpenChange={(open) => {
          if (!open) void closeQrModal(true)
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{qrModal.label} 扫码登录</DialogTitle>
            <DialogDescription>
              登录态仅保存在官方数据中台，不会影响「账号管理」里的发布账号。
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col items-center gap-4 py-3">
            {qrModal.loading ? (
              <div className="flex h-56 w-56 flex-col items-center justify-center gap-2 rounded-xl border border-border bg-muted/30 text-xs text-muted-foreground">
                <Loader2 className="h-6 w-6 animate-spin" />
                <span>正在获取官方二维码…</span>
              </div>
            ) : qrModal.qrImage ? (
              <div className="overflow-hidden rounded-xl border border-border bg-white p-3">
                <img
                  src={qrModal.qrImage}
                  alt={`${qrModal.label} 登录二维码`}
                  className="max-h-64 max-w-64 object-contain"
                />
              </div>
            ) : null}

            {qrModal.error ? (
              <div className="w-full rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-center text-xs text-destructive">
                {qrModal.error}
              </div>
            ) : (
              <div className="text-center text-xs text-muted-foreground">
                <div className="font-medium text-foreground">{qrModal.message}</div>
                {qrModal.status === "waiting" && !qrModal.loading && (
                  <div className="mt-1">剩余有效时间约 {qrModal.remaining} 秒</div>
                )}
              </div>
            )}

            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={qrModal.loading}
                onClick={() => void startQrLogin(qrModal.platform, qrModal.label)}
              >
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                刷新二维码
              </Button>
              <Button size="sm" variant="ghost" onClick={() => void closeQrModal(true)}>
                取消
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {cookiePlatform && (
        <div className="space-y-3 rounded-xl border border-border bg-card/80 p-4">
          <div className="flex items-center justify-between">
            <Label className="text-sm font-medium">
              导入 {statuses[cookiePlatform]?.label || cookiePlatform} 登录态（支持 Cookie 字符串或 StorageState JSON）
            </Label>
            <Button size="sm" variant="ghost" onClick={() => setCookiePlatform(null)}>
              取消
            </Button>
          </div>
          <Textarea
            rows={4}
            value={cookieInput}
            onChange={(e) => setCookieInput(e.target.value)}
            placeholder="粘贴浏览器 Request Headers 中的 Cookie 字符串，或 Playwright storage_state JSON"
          />
          <div className="flex justify-end gap-2">
            <Button size="sm" onClick={() => void handleSaveCookie()} disabled={savingCookie || !cookieInput.trim()}>
              {savingCookie && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              保存登录态
            </Button>
          </div>
        </div>
      )}

      <div className="space-y-4 rounded-xl border border-border bg-card/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-foreground">商业数据直采</h3>
            <p className="text-xs text-muted-foreground">
              直接复用上方扫码登录的商业平台会话抓取数据，结果自动保存快照
            </p>
          </div>
          <div className="flex items-center gap-2">
            {platformList.map((p) => (
              <Button
                key={p.platform}
                size="sm"
                variant={selectedPlatform === p.platform ? "default" : "outline"}
                onClick={() => {
                  setSelectedPlatform(p.platform)
                  setParamValues({})
                  setCrawlError(null)
                }}
              >
                {p.label}
              </Button>
            ))}
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-3">
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">采集动作</Label>
            <Select value={currentAction?.key || ""} onValueChange={(v) => setSelectedAction(v)}>
              <SelectTrigger>
                <SelectValue placeholder="选择动作" />
              </SelectTrigger>
              <SelectContent>
                {(currentInfo?.actions || []).map((act) => (
                  <SelectItem key={act.key} value={act.key}>
                    {act.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {(currentAction?.required_params || []).map((param) => (
            <div key={param} className="space-y-1.5">
              <Label className="text-xs text-muted-foreground">{param}</Label>
              <Input
                value={paramValues[param] || ""}
                onChange={(e) => setParamValues((prev) => ({ ...prev, [param]: e.target.value }))}
                placeholder={PARAM_PLACEHOLDERS[param] || `输入 ${param}`}
              />
            </div>
          ))}

          <div className="flex items-end">
            <Button className="w-full md:w-auto" onClick={() => void handleCrawl()} disabled={crawling}>
              {crawling ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Play className="mr-1.5 h-4 w-4" />}
              立即直采
            </Button>
          </div>
        </div>

        {crawlError && (
          <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {crawlError}
          </div>
        )}

        {crawlResult && (
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>
                共获取 <strong className="text-foreground">{crawlResult.count}</strong> 条 · 耗时 {crawlResult.elapsed_ms} ms
                {crawlResult.snapshot_id ? ` · 快照 #${crawlResult.snapshot_id}` : ""}
              </span>
            </div>
            <div className="max-h-[420px] overflow-auto rounded-lg border border-border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-12">#</TableHead>
                    <TableHead>名称 / 标题</TableHead>
                    <TableHead>ID</TableHead>
                    <TableHead>核心指标摘要</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {crawlResult.items.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={4} className="py-6 text-center text-xs text-muted-foreground">
                        已返回原始结构，但未解析出列表条目
                      </TableCell>
                    </TableRow>
                  ) : (
                    crawlResult.items.slice(0, 50).map((item, idx) => {
                      const title = String(
                        item.title ?? item.nickname ?? item.nick_name ?? item.name ?? item.display_title ?? "—"
                      )
                      const id = String(
                        item.user_id ?? item.userId ?? item.note_id ?? item.id ?? item.o_author_id ?? "—"
                      )
                      const summary = Object.entries(item)
                        .filter(([, v]) => v !== null && v !== undefined && typeof v !== "object")
                        .slice(0, 4)
                        .map(([k, v]) => `${k}: ${v}`)
                        .join(" · ")
                      return (
                        <TableRow key={idx}>
                          <TableCell className="text-xs text-muted-foreground">{idx + 1}</TableCell>
                          <TableCell className="max-w-[260px] truncate text-xs font-medium">{title}</TableCell>
                          <TableCell className="font-mono text-xs text-muted-foreground">{id}</TableCell>
                          <TableCell className="max-w-[420px] truncate text-xs text-muted-foreground">{summary}</TableCell>
                        </TableRow>
                      )
                    })
                  )}
                </TableBody>
              </Table>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
