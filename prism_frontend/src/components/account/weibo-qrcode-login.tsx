"use client"

/**
 * 微博扫码登录面板（「添加账号」弹窗内嵌，仅 platform=weibo 且选择「扫码登录」时渲染）。
 *
 * 与其它平台的 /api/v1/auth/qrcode/* 流程不同：微博走平台专属路由，由后端直接对接
 * login.sina.com.cn 的 sso/qrcode 接口并代持 CookieJar：
 *   1) POST /api/v1/platforms/weibo/qrcode/start  {account_id, name?, note?}
 *        → { success, qrid, image, expires_in }
 *   2) GET  /api/v1/platforms/weibo/qrcode/poll?qrid=...
 *        → { success, status: pending|scanned|confirmed|expired|failed, redirect?, message? }
 *   3) 确认后 POST /api/v1/platforms/weibo/qrcode/finish?qrid=...&redirect=...
 *        → 后端换取 Cookie 并注册账号，返回 { success, account }
 *
 * 「浏览器登录」「从本机 Chrome 导入」仍由账号页原有逻辑处理，本组件不接管。
 */

import { useCallback, useEffect, useRef, useState } from "react"
import { Loader2, QrCode, RefreshCcw } from "lucide-react"

import { Button } from "@/components/ui/button"
import { backendBaseUrl } from "@/lib/env"

type WeiboQrStatus = "pending" | "scanned" | "confirmed" | "expired" | "failed"

interface WeiboQrStartResponse {
  success?: boolean
  qrid?: string
  image?: string
  expires_in?: number
  message?: string
  detail?: string
}

interface WeiboQrPollResponse {
  success?: boolean
  status?: WeiboQrStatus
  redirect?: string
  message?: string
  detail?: string
}

interface WeiboAccount {
  account_id?: string
  name?: string
  user_id?: string
  avatar?: string
}

interface WeiboQrFinishResponse {
  success?: boolean
  account?: WeiboAccount
  message?: string
  detail?: string
}

interface Props {
  accountId: string
  /** 用户填写的昵称；留空时后端按微博资料回填 */
  name?: string
  /** 备注 */
  note?: string
  /** 账号已入库时回调（父级负责刷新列表、置为 success 并关闭弹窗）。 */
  onBound?: (account?: WeiboAccount) => void
}

const STATUS_TEXT: Record<WeiboQrStatus, string> = {
  pending: "请使用微博 App 扫描二维码",
  scanned: "已扫码，请在手机上确认登录…",
  confirmed: "已确认，正在写入账号…",
  expired: "二维码已过期，请重新获取",
  failed: "登录失败，请重新获取二维码",
}

function errorText(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object") {
    const detail = payload as { detail?: unknown; message?: unknown; error?: unknown }
    for (const value of [detail.detail, detail.error, detail.message]) {
      if (typeof value === "string" && value.trim()) return value
    }
  }
  return fallback
}

export function WeiboQrcodeLogin({ accountId, name, note, onBound }: Props) {
  const [qrid, setQrid] = useState("")
  const [image, setImage] = useState("")
  const [status, setStatus] = useState<WeiboQrStatus>("pending")
  const [message, setMessage] = useState("")
  const [busy, setBusy] = useState(false)
  const started = useRef(false)
  const finished = useRef(false)
  // 父级每次渲染都会传入新的 onBound，用 ref 固定引用，避免轮询 effect 被反复重启。
  const onBoundRef = useRef(onBound)
  useEffect(() => {
    onBoundRef.current = onBound
  }, [onBound])

  const start = useCallback(async () => {
    setBusy(true)
    setQrid("")
    setImage("")
    setStatus("pending")
    setMessage("")
    finished.current = false
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/platforms/weibo/qrcode/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: accountId, name: name || "", note: note || "" }),
      })
      const payload = (await response.json().catch(() => ({}))) as WeiboQrStartResponse
      if (!response.ok || !payload?.success || !payload?.qrid || !payload?.image) {
        throw new Error(errorText(payload, `二维码获取失败（HTTP ${response.status}）`))
      }
      setQrid(payload.qrid)
      setImage(payload.image)
      setStatus("pending")
      if (payload.message) setMessage(payload.message)
    } catch (error) {
      setStatus("failed")
      setMessage(error instanceof Error ? error.message : "二维码获取失败，请重试")
    } finally {
      setBusy(false)
    }
  }, [accountId, name, note])

  // 首次挂载即取码；「刷新二维码」走同一入口。
  useEffect(() => {
    if (started.current) return
    started.current = true
    void start()
  }, [start])

  const finish = useCallback(
    // redirect 可以省略：实测确认回包只有 alt 票据，回调地址由后端用 alt 换，
    // 此时 poll 返回的 redirect 为空，仍应继续走 finish 入库。
    async (redirect?: string) => {
      if (finished.current) return
      finished.current = true
      setStatus("confirmed")
      try {
        const params = new URLSearchParams({ qrid })
        if (redirect) params.set("redirect", redirect)
        const response = await fetch(`${backendBaseUrl}/api/v1/platforms/weibo/qrcode/finish?${params.toString()}`, {
          method: "POST",
        })
        const payload = (await response.json().catch(() => ({}))) as WeiboQrFinishResponse
        if (!response.ok || !payload?.success) {
          throw new Error(errorText(payload, `账号写入失败（HTTP ${response.status}）`))
        }
        onBoundRef.current?.(payload.account)
      } catch (error) {
        finished.current = false
        setStatus("failed")
        setMessage(error instanceof Error ? error.message : "账号写入失败，请重试")
      }
    },
    [qrid]
  )

  // 轮询扫码状态：pending / scanned 继续，confirmed 触发入库，expired / failed 停止。
  useEffect(() => {
    if (!qrid) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const response = await fetch(
          `${backendBaseUrl}/api/v1/platforms/weibo/qrcode/poll?qrid=${encodeURIComponent(qrid)}`,
          { cache: "no-store" }
        )
        if (!response.ok) {
          if (response.status === 404 || response.status === 410) {
            if (!cancelled) setStatus("expired")
            return
          }
          throw new Error(`Status ${response.status}`)
        }
        const payload = (await response.json().catch(() => ({}))) as WeiboQrPollResponse
        if (cancelled) return
        const next: WeiboQrStatus = payload?.status || "pending"
        if (payload?.message) setMessage(payload.message)
        if (next === "confirmed") {
          // 回调地址可能为空（微博只回 alt 票据，由后端兑换），照样触发入库。
          await finish(payload?.redirect || undefined)
          return
        }
        setStatus(next)
        if (next === "expired" || next === "failed") return
      } catch (error) {
        console.warn("Weibo QR poll failed", error)
      }
      if (!cancelled) timer = setTimeout(poll, 2000)
    }
    void poll()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [finish, qrid])

  const expired = status === "expired" || status === "failed"

  return (
    <div className="flex flex-col items-center gap-3">
      {image && !expired && (
        <>
          {/* 微博二维码是 data URL，直接交给 img 渲染（Next Image 不支持 data URL） */}
          <img
            src={image}
            alt="微博登录二维码"
            width={200}
            height={200}
            className="h-40 w-40 rounded-2xl border border-border/70 bg-white p-3"
          />
          <p className="text-xs text-muted-foreground">{STATUS_TEXT[status]}</p>
        </>
      )}
      {expired && (
        <p role="alert" className="text-xs text-destructive">
          {message || STATUS_TEXT[status]}
        </p>
      )}
      {status === "scanned" && (
        <p className="flex items-center gap-1 text-[11px] text-amber-300/90">
          <Loader2 className="h-3 w-3 animate-spin" />
          等待手机端确认
        </p>
      )}
      <Button size="sm" variant="ghost" className="rounded-xl bg-black" disabled={busy} onClick={() => void start()}>
        {busy ? (
          <Loader2 className="mr-1 h-4 w-4 animate-spin" />
        ) : expired ? (
          <RefreshCcw className="mr-1 h-4 w-4" />
        ) : (
          <QrCode className="mr-1 h-4 w-4" />
        )}
        刷新二维码
      </Button>
      <p className="max-w-xs text-center text-[11px] leading-4 text-muted-foreground">
        扫码登录会直接写入 Cookie 并自动回填微博 uid；如仍提示缺少 uid，可在账号「编辑」里手动补填。
      </p>
    </div>
  )
}
