"use client"

import { useCallback, useEffect, useState } from "react"
import { Eye, EyeOff, Loader2, Lock, Save } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { useToast } from "@/components/ui/use-toast"
import { API_ENDPOINTS } from "@/lib/env"

type DashboardAuth = {
  username: string
  password: string
  source: string
  default_password: string
}

/**
 * Hermes Dashboard 登录凭据。
 *
 * 背景：Hermes 不允许「非回环 + 无认证」的公开面板（它 fail-closed），
 * 容器绑 0.0.0.0 时必须带 basic_auth。所以这里不提供「关闭认证」，
 * 而是把密码从随机改成固定的默认值，并允许在这里随时修改。
 */
export function HermesDashboardAuthCard() {
  const { toast } = useToast()
  const [loading, setLoading] = useState({ hydrate: true, save: false })
  const [username, setUsername] = useState("prism")
  const [password, setPassword] = useState("")
  const [savedPassword, setSavedPassword] = useState("")
  const [reveal, setReveal] = useState(false)

  const hydrate = useCallback(async () => {
    setLoading((prev) => ({ ...prev, hydrate: true }))
    try {
      const response = await fetch(`${API_ENDPOINTS.base}/api/v1/agent/config/hermes/dashboard/auth`, {
        cache: "no-store",
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || "读取登录凭据失败")
      }
      const data = (payload?.data || {}) as DashboardAuth
      setUsername(data.username || "prism")
      setSavedPassword(data.password || "")
      setPassword(data.password || "")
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
    if (!password.trim()) {
      toast({ variant: "destructive", title: "密码不能为空" })
      return
    }
    setLoading((prev) => ({ ...prev, save: true }))
    try {
      const response = await fetch(`${API_ENDPOINTS.base}/api/v1/agent/config/hermes/dashboard/auth`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: username.trim() || undefined, password }),
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || "保存失败")
      }
      setSavedPassword(password)
      toast({
        title: "已保存",
        description: payload?.data?.message || "重启 Hermes Dashboard 后生效",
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

  const dirty = password !== savedPassword

  return (
    <Card className="border-border/70 bg-card">
      <CardContent className="space-y-4 pt-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="rounded-lg bg-black p-2">
              <Lock className="h-4 w-4 text-foreground/70" />
            </div>
            <div>
              <div className="font-medium text-foreground">Hermes Dashboard 登录</div>
              <div className="mt-0.5 text-sm text-muted-foreground">
                浏览器打开 Agent 面板时用的账号密码。改完需重启 Hermes Dashboard 生效。
              </div>
            </div>
          </div>
          <Badge variant={dirty ? "outline" : "secondary"} className="shrink-0">
            {dirty ? "未保存" : "已生效"}
          </Badge>
        </div>

        {loading.hydrate ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            正在读取…
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="grid gap-2">
              <Label htmlFor="hermes-dash-user" className="text-xs text-muted-foreground">
                用户名
              </Label>
              <Input
                id="hermes-dash-user"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                placeholder="prism"
                autoComplete="username"
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="hermes-dash-pass" className="text-xs text-muted-foreground">
                密码
              </Label>
              <div className="flex gap-2">
                <Input
                  id="hermes-dash-pass"
                  type={reveal ? "text" : "password"}
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="设置新密码"
                  autoComplete="new-password"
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
            </div>
          </div>
        )}

        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-muted-foreground">
            Hermes 不支持无密码公开访问；面板带完整 agent 执行权限，建议保留密码。
          </p>
          <Button onClick={save} disabled={loading.save || loading.hydrate || !dirty} className="shrink-0">
            {loading.save ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Save className="mr-2 h-4 w-4" />}
            保存
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}