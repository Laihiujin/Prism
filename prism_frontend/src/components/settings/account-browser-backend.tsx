"use client"

import { useCallback, useEffect, useState } from "react"
import { Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { backendBaseUrl } from "@/lib/env"

type Backend = "patchright" | "persona"

type AccountItem = {
  account_id: string
  name: string
  platform: string
  login_status?: string | null
}

type EngineState = {
  backend: Backend
  engine?: string
  persona_profile_id?: string | null
}

const BACKEND_LABEL: Record<Backend, string> = {
  patchright: "Patchright",
  persona: "Persona",
}

const PLATFORM_LABEL: Record<string, string> = {
  douyin: "抖音",
  bilibili: "B站",
  channels: "视频号",
  xiaohongshu: "小红书",
  kuaishou: "快手",
  tiktok: "TikTok",
  youtube: "YouTube",
}

/**
 * 按账号切换浏览器后端。
 *
 * 两者不是同一件事，直接影响能不能发大视频：
 * - Patchright：Prism 自己 launch()，文件按本地路径注入，大小不限。
 * - Persona：connect_over_cdp 附着，Playwright 需把文件内容走协议传输，
 *   单个文件达到 50MB 即被拒绝（Cannot transfer files larger than 50Mb…）。
 */
export function AccountBrowserBackendCard() {
  const [accounts, setAccounts] = useState<AccountItem[]>([])
  const [engines, setEngines] = useState<Record<string, EngineState>>({})
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState("")
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")

  const loadEngines = useCallback(async (items: AccountItem[]) => {
    const entries = await Promise.all(
      items.map(async (item) => {
        try {
          const response = await fetch(
            `${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(item.account_id)}/browser-engine`,
            { cache: "no-store" },
          )
          const data = await response.json()
          const result = data?.result ?? data?.data
          if (!response.ok || !result) return [item.account_id, null] as const
          return [
            item.account_id,
            {
              backend: (result.backend || result.browser_backend) as Backend,
              engine: result.engine,
              persona_profile_id: result.persona_profile_id,
            },
          ] as const
        } catch {
          return [item.account_id, null] as const
        }
      }),
    )
    const next: Record<string, EngineState> = {}
    for (const [id, value] of entries) {
      if (value) next[id] = value
    }
    setEngines(next)
  }, [])

  useEffect(() => {
    let alive = true
    void (async () => {
      try {
        const response = await fetch(`${backendBaseUrl}/api/v1/accounts?limit=1000`, { cache: "no-store" })
        const data = await response.json()
        const items: AccountItem[] = data?.items ?? data?.data?.items ?? []
        if (!alive) return
        setAccounts(items)
        await loadEngines(items)
      } catch (problem) {
        if (alive) setError(problem instanceof Error ? problem.message : "读取账号失败")
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [loadEngines])

  const apply = async (account: AccountItem, backend: Backend) => {
    setBusyId(account.account_id)
    setError("")
    setMessage("")
    try {
      const response = await fetch(
        `${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(account.account_id)}/browser-engine`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ backend }),
        },
      )
      const data = await response.json()
      const result = data?.result ?? data?.data
      if (!response.ok || !result) throw new Error(data?.detail || "切换失败")
      setEngines((prev) => ({
        ...prev,
        [account.account_id]: {
          backend: (result.backend || result.browser_backend) as Backend,
          engine: result.engine,
          persona_profile_id: result.persona_profile_id,
        },
      }))
      setMessage(
        `${account.name} 已切换到 ${BACKEND_LABEL[backend]}` +
          (backend === "persona" ? "：走 CDP 附着，单个视频上限 50MB。" : "：本机启动，视频大小不限。"),
      )
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "切换失败")
    } finally {
      setBusyId("")
    }
  }

  return (
    <div className="rounded-xl border border-border/70 bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm text-muted-foreground">按账号切换浏览器后端</div>
          <div className="mt-1 text-xs text-muted-foreground">
            Patchright 由 Prism 本机启动，发布视频不受大小限制；Persona 经 CDP 附着固定身份环境，
            但单个文件达到 50MB 会被 Playwright 拒绝。换后端等于换浏览器，平台可能判为新设备。
          </div>
        </div>
        <Button
          variant="secondary"
          disabled={loading || Boolean(busyId)}
          onClick={() => {
            setLoading(true)
            setError("")
            void (async () => {
              try {
                const response = await fetch(`${backendBaseUrl}/api/v1/accounts?limit=1000`, { cache: "no-store" })
                const data = await response.json()
                const items: AccountItem[] = data?.items ?? data?.data?.items ?? []
                setAccounts(items)
                await loadEngines(items)
              } catch (problem) {
                setError(problem instanceof Error ? problem.message : "刷新失败")
              } finally {
                setLoading(false)
              }
            })()
          }}
        >
          刷新
        </Button>
      </div>

      {loading ? (
        <div className="mt-4 flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          读取账号…
        </div>
      ) : accounts.length === 0 ? (
        <p className="mt-4 text-xs text-muted-foreground">暂无账号。</p>
      ) : (
        <div className="mt-4 divide-y divide-border/60">
          {accounts.map((account) => {
            const state = engines[account.account_id]
            const current = state?.backend
            const rowBusy = busyId === account.account_id
            return (
              <div key={account.account_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium text-foreground">
                    {account.name || account.account_id}
                  </div>
                  <div className="mt-0.5 text-xs text-muted-foreground">
                    {PLATFORM_LABEL[account.platform] ?? account.platform}
                    {current === "persona" && state?.engine ? ` · Persona 引擎 ${state.engine}` : ""}
                    {current === undefined ? " · 未绑定（跟随默认后端）" : ""}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {rowBusy ? <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /> : null}
                  {(["patchright", "persona"] as const).map((backend) => (
                    <Button
                      key={backend}
                      size="sm"
                      variant={current === backend ? "default" : "secondary"}
                      disabled={rowBusy || Boolean(busyId) || current === backend}
                      onClick={() => void apply(account, backend)}
                    >
                      {BACKEND_LABEL[backend]}
                    </Button>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {error ? (
        <p role="alert" className="mt-3 text-xs text-destructive">
          {error}
        </p>
      ) : null}
      {message ? (
        <p role="status" className="mt-3 text-xs text-muted-foreground">
          {message}
        </p>
      ) : null}
    </div>
  )
}