"use client"

import { useCallback, useEffect, useState } from "react"
import { Eye, EyeOff, Loader2, Monitor, Save } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { useToast } from "@/components/ui/use-toast"
import { API_ENDPOINTS } from "@/lib/env"
import { isLanHost } from "@/lib/lan-host"

type DesktopStatus = {
  enabled: boolean
  local_only: boolean
  auth_enabled: boolean
  bot_lan_enabled: boolean
  url: string
}

const DESKTOP_PORT = "16080"
const LOOPBACK = ["127.0.0.1", "localhost", "[::1]"]

/**
 * Docker 远程桌面（noVNC）密码。
 *
 * 桌面端口在本机与局域网都是 16080。后端会按调用方主机改写入口地址，这里再用
 * 当前页面的主机名兜一次底：避免把局域网访问者送到他们自己电脑的 127.0.0.1。
 */
function desktopUrlFrom(status: DesktopStatus): string {
  try {
    const url = new URL(status.url)
    if (typeof window === "undefined") return url.toString()
    const host = window.location.hostname
    if (!isLanHost(host)) {
      return `${window.location.origin}/_vnc/shared/vnc.html?autoconnect=1&resize=scale&path=_vnc/shared/websockify`
    }
    if (!LOOPBACK.includes(host)) {
      url.hostname = host
      url.port = DESKTOP_PORT
    }
    return url.toString()
  } catch {
    return status.url
  }
}

export function RemoteDesktopSettingsCard() {
  const { toast } = useToast()
  const [status, setStatus] = useState<DesktopStatus | null>(null)
  const [password, setPassword] = useState("")
  const [reveal, setReveal] = useState(false)
  const [loading, setLoading] = useState({ hydrate: true, save: false })

  const hydrate = useCallback(async () => {
    setLoading((prev) => ({ ...prev, hydrate: true }))
    try {
      const response = await fetch(`${API_ENDPOINTS.base}/api/v1/system/remote-desktop`, {
        cache: "no-store",
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || "读取远程桌面状态失败")
      }
      setStatus(payload.data as DesktopStatus)
    } catch (error) {
      toast({
        variant: "destructive",
        title: "读取失败",
        description: error instanceof Error ? error.message : String(error),
      })
    } finally {
      setLoading((prev) => ({ ...prev, hydrate: false }))
    }
  }, [toast])

  useEffect(() => {
    void hydrate()
  }, [hydrate])

  const save = async () => {
    setLoading((prev) => ({ ...prev, save: true }))
    try {
      const response = await fetch(`${API_ENDPOINTS.base}/api/v1/system/remote-desktop`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || "保存失败")
      }
      setStatus(payload.data as DesktopStatus)
      setPassword("")
      toast({
        title: "已保存",
        description: "桌面连接会自动重连，不会关闭容器里已打开的浏览器。",
      })
    } catch (error) {
      toast({
        variant: "destructive",
        title: "保存失败",
        description: error instanceof Error ? error.message : String(error),
      })
    } finally {
      setLoading((prev) => ({ ...prev, save: false }))
    }
  }

  const openUrl = status ? desktopUrlFrom(status) : ""

  const saveBotLan = async (enabled: boolean) => {
    setLoading((prev) => ({ ...prev, save: true }))
    try {
      const response = await fetch(`${API_ENDPOINTS.base}/api/v1/system/remote-desktop/bot-lan`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || "保存失败")
      }
      setStatus(payload.data as DesktopStatus)
      toast({
        title: "已记录",
        description: enabled
          ? "内置电脑将开放到局域网；重建 hermes-bot-1..4 后生效。"
          : "内置电脑将收回本机；重建 hermes-bot-1..4 后生效。",
      })
    } catch (error) {
      toast({
        variant: "destructive",
        title: "保存失败",
        description: error instanceof Error ? error.message : String(error),
      })
    } finally {
      setLoading((prev) => ({ ...prev, save: false }))
    }
  }

  return (
    <Card className="border-border/70 bg-card">
      <CardContent className="space-y-4 pt-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="rounded-lg bg-black p-2">
              <Monitor className="h-4 w-4 text-foreground/70" />
            </div>
            <div>
              <div className="font-medium text-foreground">Docker 远程桌面</div>
              <div className="mt-0.5 text-sm text-muted-foreground">
                容器里的完整浏览器桌面（noVNC）。本机与局域网 16080 端口均可访问，设密码后连接需要验证。
              </div>
            </div>
          </div>
          {status ? (
            <Badge variant={status.auth_enabled ? "secondary" : "outline"} className="shrink-0">
              {status.auth_enabled ? "已设密码" : "免密"}
            </Badge>
          ) : null}
        </div>

        {loading.hydrate ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取…
          </div>
        ) : !status?.enabled ? (
          <p className="text-sm text-muted-foreground">当前不是已配置的 Docker 桌面环境。</p>
        ) : (
          <>
            <div className="flex items-start justify-between gap-3 rounded-lg border border-border/70 p-3">
              <div>
                <div className="text-sm font-medium text-foreground">内置电脑开放到局域网</div>
                <div className="mt-0.5 text-xs text-muted-foreground">
                  Hermes 1–4 的桌面（端口 16181–16184）。开启后同一局域网内的设备都能看到并操作，
                  这几个桌面没有密码保护。端口绑定在容器创建时固定，改完需重建 hermes-bot-1..4。
                </div>
              </div>
              <Button
                type="button"
                variant={status.bot_lan_enabled ? "default" : "outline"}
                size="sm"
                className="shrink-0"
                disabled={loading.save}
                onClick={() => void saveBotLan(!status.bot_lan_enabled)}
              >
                {status.bot_lan_enabled ? "已开放" : "仅本机"}
              </Button>
            </div>

            <div className="grid gap-2">
              <Label htmlFor="remote-desktop-pass" className="text-xs text-muted-foreground">
                桌面密码（6–8 位，留空则免密）
              </Label>
              <div className="flex gap-2">
                <Input
                  id="remote-desktop-pass"
                  type={reveal ? "text" : "password"}
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="留空即关闭密码"
                  autoComplete="new-password"
                  maxLength={8}
                />
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  className="shrink-0"
                  onClick={() => setReveal((value) => !value)}
                  aria-label={reveal ? "隐藏密码" : "显示密码"}
                >
                  {reveal ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                不会回显已保存的密码；改完只重启 VNC 传输，容器里的浏览器保持不动。
              </p>
            </div>

            <div className="flex items-center justify-between gap-3">
              <a
                className="text-sm underline underline-offset-4"
                href={openUrl}
                target="_blank"
                rel="noreferrer"
              >
                打开完整浏览器桌面
              </a>
              <Button onClick={save} disabled={loading.save} className="shrink-0">
                {loading.save ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Save className="mr-2 h-4 w-4" />}
                保存桌面密码
              </Button>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  )
}