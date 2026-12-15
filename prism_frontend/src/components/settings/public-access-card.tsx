"use client"

import { useCallback, useEffect, useState } from "react"
import { ArrowUpRight, Copy, Globe, Loader2, RefreshCw } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Switch } from "@/components/ui/switch"
import { useToast } from "@/components/ui/use-toast"
import { API_ENDPOINTS } from "@/lib/env"

type PublicAccessState = {
  enabled: boolean
  connected: boolean
  public_url: string | null
  updated_at?: string | null
  temporary?: boolean
  mode?: string
}

export function PublicAccessCard() {
  const { toast } = useToast()
  const [state, setState] = useState<PublicAccessState | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await fetch(`${API_ENDPOINTS.base}/api/v1/system/public-access`, {
        cache: "no-store",
      })
      const json = await res.json().catch(() => null)
      if (res.ok && json?.data) {
        setState(json.data as PublicAccessState)
        return json.data as PublicAccessState
      }
    } catch {
      // non-fatal
    } finally {
      setLoading(false)
    }
    return null
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleToggle = async (nextEnabled: boolean) => {
    setSaving(true)
    try {
      const res = await fetch(`${API_ENDPOINTS.base}/api/v1/system/public-access`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: nextEnabled }),
      })
      const json = await res.json().catch(() => ({}))
      if (!res.ok || json?.success === false) {
        throw new Error(json?.detail || `HTTP ${res.status}`)
      }
      setState(json.data as PublicAccessState)
      toast({
        title: nextEnabled ? "已开启公网访问" : "已关闭公网访问",
        description: nextEnabled ? "正在等待 Cloudflare 隧道分配公网地址（约 5 秒）…" : "公网隧道将在数秒内断开。",
      })

      // 轮询等待 cms-tunnel 写回最新 public.json（最多约 20 秒）
      for (let i = 0; i < 10; i++) {
        await new Promise((r) => setTimeout(r, 2000))
        const latest = await load()
        if (!latest) continue
        if (nextEnabled && latest.public_url) {
          toast({ title: "公网地址已就绪", description: latest.public_url })
          break
        }
        if (!nextEnabled && !latest.public_url) {
          break
        }
      }
    } catch (err) {
      toast({ variant: "destructive", title: "切换公网访问失败", description: String(err) })
    } finally {
      setSaving(false)
    }
  }

  const copyText = async (label: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value)
      toast({ title: `已复制${label}` })
    } catch {
      toast({ variant: "destructive", title: "复制失败" })
    }
  }

  const currentOrigin = typeof window !== "undefined" ? window.location.origin : ""

  return (
    <Card className="border-border bg-card">
      <CardContent className="space-y-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Globe className="h-4 w-4 text-foreground/80" />
              <h3 className="text-sm font-semibold text-foreground">公网访问（Cloudflare 隧道映射）</h3>
              <Badge variant="outline" className="border-border bg-black font-terminal text-[10px]">
                {loading
                  ? "检测中"
                  : state?.enabled && state?.public_url
                    ? "已连接"
                    : state?.enabled
                      ? "连接中…"
                      : "已关闭"}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              开启后通过同源 HTTPS 网关暴露控制台、全部 5 台 VNC 桌面（共享电脑 + Hermes 1–4）与 Hermes Dashboard；无需重启容器，约 5 秒生效。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void load()}
              disabled={loading || saving}
              className="h-8 border-border bg-black px-2.5 text-xs hover:border-border hover:bg-accent"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            </Button>
            <div className="flex items-center gap-2 border border-border bg-black px-3 py-1.5">
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />}
              <span className="text-xs text-foreground">{state?.enabled ? "公网已开" : "仅内网"}</span>
              <Switch
                checked={Boolean(state?.enabled)}
                disabled={loading || saving}
                onCheckedChange={(checked) => void handleToggle(checked)}
                aria-label="切换公网访问"
              />
            </div>
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-1.5 border border-border bg-black p-3">
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span>当前公网 HTTPS 地址</span>
              {state?.public_url && (
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void copyText("公网地址", state.public_url!)}
                    className="inline-flex items-center gap-1 text-foreground hover:underline"
                  >
                    <Copy className="h-3 w-3" />
                    复制
                  </button>
                  <a
                    href={state.public_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-0.5 text-foreground hover:underline"
                  >
                    打开
                    <ArrowUpRight className="h-3 w-3" />
                  </a>
                </div>
              )}
            </div>
            <div className="truncate font-terminal text-xs text-foreground">
              {state?.public_url
                ? state.public_url
                : state?.enabled
                  ? "隧道启动中，请稍候点击刷新…"
                  : "未开启公网访问"}
            </div>
          </div>

          <div className="space-y-1.5 border border-border bg-black p-3">
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span>当前访问入口</span>
              {currentOrigin && (
                <button
                  type="button"
                  onClick={() => void copyText("当前入口", currentOrigin)}
                  className="inline-flex items-center gap-1 text-foreground hover:underline"
                >
                  <Copy className="h-3 w-3" />
                  复制
                </button>
              )}
            </div>
            <div className="truncate font-terminal text-xs text-foreground">
              {currentOrigin || "—"}
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
