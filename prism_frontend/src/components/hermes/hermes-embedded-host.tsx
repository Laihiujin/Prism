"use client"

import { useEffect, useMemo, useState } from "react"

import { API_ENDPOINTS } from "@/lib/env"
import { resolveRuntimeBackendBase } from "@/lib/runtime-backend"

const FALLBACK_DASHBOARD_URL = "http://127.0.0.1:9119"
const STARTUP_ERROR_FALLBACK = "Hermes Dashboard failed to start. Check the Hermes runtime and model configuration."

type HermesRuntime = {
  agent_installed?: boolean
  official_dashboard_installed?: boolean
  dashboard_running?: boolean
  dashboard_url?: string
  dashboard_port?: number
}

function extractRuntime(payload: unknown): HermesRuntime | null {
  if (!payload || typeof payload !== "object") {
    return null
  }

  const data = (payload as { data?: HermesRuntime | { runtime?: HermesRuntime } }).data
  if (!data || typeof data !== "object") {
    return null
  }

  if ("runtime" in data && data.runtime && typeof data.runtime === "object") {
    return data.runtime
  }

  return data as HermesRuntime
}

function extractErrorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === "object") {
    const responsePayload = payload as {
      message?: string
      detail?: string
      data?: { message?: string }
    }
    const candidate =
      responsePayload.data?.message || responsePayload.message || responsePayload.detail || ""
    if (String(candidate).trim()) {
      return String(candidate).trim()
    }
  }

  return `${STARTUP_ERROR_FALLBACK} (${status})`
}

export function HermesEmbeddedHost({ active }: { active: boolean }) {
  const [backendBase, setBackendBase] = useState(API_ENDPOINTS.base)
  const [dashboardUrl, setDashboardUrl] = useState(FALLBACK_DASHBOARD_URL)
  const [retryToken, setRetryToken] = useState(0)
  const [ready, setReady] = useState(false)
  const [booting, setBooting] = useState(false)
  const [startupError, setStartupError] = useState("")

  // 默认设置 Hermes Dashboard 语言为简体中文（不覆盖用户手动切换后的选择）
  useEffect(() => {
    try {
      if (!window.localStorage.getItem("hermes-locale")) {
        window.localStorage.setItem("hermes-locale", "zh")
      }
    } catch {
      // ignore storage restrictions
    }
  }, [])

  useEffect(() => {
    let activeRequest = true

    const applyRuntime = async (runtime: HermesRuntime | null): Promise<boolean> => {
      const runtimeUrl = String(runtime?.dashboard_url || "").trim()
      if (!runtime) return false
      if (runtime.dashboard_running) {
        const url = new URL(runtimeUrl || FALLBACK_DASHBOARD_URL)
        const isLoopback = (host: string) => ["localhost", "127.0.0.1", "[::1]"].includes(host)
        const localOnly = isLoopback(url.hostname) && !isLoopback(window.location.hostname)
        if (localOnly) {
          const route = await fetch("/hermes-dashboard/login", { cache: "no-store" }).catch(() => null)
          if (!activeRequest) return true
          if (route?.ok && route.headers.get("content-type")?.includes("text/html")) {
            setReady(true)
            setDashboardUrl("/hermes-dashboard/")
            setStartupError("")
            return true
          }
          setReady(false)
          setStartupError("Hermes Dashboard 已运行，但当前只对宿主机开放。请在宿主机打开 Prism，或让管理员配置受认证的 Dashboard 访问地址。")
        } else {
          setReady(true)
          setDashboardUrl(url.href)
          setStartupError("")
        }
        // Running in another container; never try to launch a duplicate.
        return true
      }
      setReady(false)
      if (runtime.agent_installed === false) {
        setStartupError("未检测到可用的 Hermes CLI，请检查开发者工具。")
      } else if (runtime.official_dashboard_installed === false) {
        setStartupError("Hermes CLI 已安装，但未找到 Dashboard 组件。")
      }
      return false
    }

    const loadRuntimeStatus = async (baseUrl: string) => {
      const response = await fetch(`${baseUrl}/api/v1/agent/config/hermes/runtime`, {
        cache: "no-store",
      })
      const payload = await response.json().catch(() => ({}))
      return extractRuntime(payload)
    }

    const boot = async () => {
      if (!active) return
      setBooting(true)
      setStartupError("")
      try {
        const baseUrl = await resolveRuntimeBackendBase()
        if (!activeRequest) {
          return
        }
        setBackendBase(baseUrl)

        const currentRuntime = await loadRuntimeStatus(baseUrl).catch(() => null)
        if (!activeRequest) {
          return
        }
        if (await applyRuntime(currentRuntime)) {
          return
        }
        if (currentRuntime && (currentRuntime.agent_installed === false || currentRuntime.official_dashboard_installed === false)) return

        const response = await fetch(`${baseUrl}/api/v1/agent/config/hermes/dashboard/start`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
          cache: "no-store",
        })
        const payload = await response.json().catch(() => ({}))
        const runtime = extractRuntime(payload)

        if (!response.ok) {
          throw new Error(extractErrorMessage(payload, response.status))
        }

        if (!activeRequest) {
          return
        }

        if (await applyRuntime(runtime)) {
          return
        }

        for (let attempt = 0; attempt < 20; attempt += 1) {
          if (!activeRequest) {
            return
          }
          await new Promise((resolve) => setTimeout(resolve, 1000))
          const nextRuntime = await loadRuntimeStatus(baseUrl).catch(() => null)
          if (await applyRuntime(nextRuntime)) {
            return
          }
        }
        setStartupError(STARTUP_ERROR_FALLBACK)
      } catch (error) {
        setStartupError(error instanceof Error ? error.message : STARTUP_ERROR_FALLBACK)
        try {
          const baseUrl = await resolveRuntimeBackendBase().catch(() => API_ENDPOINTS.base)
          const runtime = await loadRuntimeStatus(baseUrl)
          await applyRuntime(runtime)
        } catch {
          // The status panel below remains available even when the backend is offline.
        }
      } finally {
        if (activeRequest) setBooting(false)
      }
    }

    void boot()
    return () => {
      activeRequest = false
    }
  }, [active, retryToken])

  const iframeSrc = useMemo(() => dashboardUrl, [dashboardUrl])

  return (
    <div
      className={
        active
          ? "absolute inset-0 z-10 bg-card"
          : "pointer-events-none absolute inset-0 -z-10 bg-card opacity-0"
      }
      data-backend-base={backendBase}
    >
      {ready ? (
        <iframe
          src={iframeSrc}
          title="Hermes Dashboard"
          className="block h-full w-full border-0 bg-card"
        />
      ) : (
        <div className="grid h-full place-items-center bg-card px-6 text-foreground">
          <div className="w-full max-w-lg rounded-2xl border border-border/70 bg-foreground/5 p-8 text-center shadow-2xl">
            <div className="text-lg font-semibold">{booting ? "正在启动 Hermes Dashboard…" : "Hermes Dashboard 暂不可用"}</div>
            <p className="mt-3 text-sm leading-6 text-muted-foreground">
              {startupError || "正在读取本地 Hermes 运行时状态。"}
            </p>
            <div className="mt-6 flex justify-center gap-3">
              <button
                type="button"
                onClick={() => setRetryToken((current) => current + 1)}
                disabled={booting}
                className="rounded-xl border border-border/70 px-4 py-2 text-sm disabled:opacity-50"
              >
                重试启动
              </button>
              <a href="/tools" className="rounded-xl bg-foreground px-4 py-2 text-sm text-background">
                打开开发者工具
              </a>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
