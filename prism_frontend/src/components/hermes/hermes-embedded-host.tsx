"use client"

import { useEffect, useState } from "react"

import { API_ENDPOINTS } from "@/lib/env"
import { resolveRuntimeBackendBase } from "@/lib/runtime-backend"

const DEFAULT_DASHBOARD_URL = "http://127.0.0.1:9119/"

type HermesRuntime = {
  dashboard_running?: boolean
  dashboard_url?: string
}

function extractRuntime(payload: unknown): HermesRuntime | null {
  if (!payload || typeof payload !== "object") return null
  const data = (payload as { data?: HermesRuntime | { runtime?: HermesRuntime } }).data
  if (!data || typeof data !== "object") return null
  if ("runtime" in data && data.runtime && typeof data.runtime === "object") {
    return data.runtime
  }
  return data as HermesRuntime
}

function resolveHostUrl(raw: string, fallback: string): string {
  const candidate = (raw || fallback).trim()
  try {
    const parsed = new URL(candidate)
    if (typeof window !== "undefined") {
      const isLoopback = (h: string) => ["localhost", "127.0.0.1", "[::1]"].includes(h)
      if (isLoopback(parsed.hostname) && !isLoopback(window.location.hostname)) {
        // Docker publishes the Dashboard on loopback only. Remote browsers
        // must use the authenticated same-origin Prism proxy instead.
        return "/hermes-dashboard"
      }
    }
    return parsed.href
  } catch {
    return fallback
  }
}

export function HermesEmbeddedHost({ active }: { active: boolean }) {
  const [backendBase, setBackendBase] = useState(API_ENDPOINTS.base)
  const [dashboardUrl, setDashboardUrl] = useState(DEFAULT_DASHBOARD_URL)

  useEffect(() => {
    try {
      if (!window.localStorage.getItem("hermes-locale")) {
        window.localStorage.setItem("hermes-locale", "zh")
      }
    } catch {
      // ignore storage restrictions
    }
    setDashboardUrl(resolveHostUrl(DEFAULT_DASHBOARD_URL, DEFAULT_DASHBOARD_URL))
  }, [])

  // 后台静默同步 runtime URL，不阻塞 iframe 渲染，避免每次切回都卡在“正在启动…”
  useEffect(() => {
    if (!active) return
    let cancelled = false
    const syncRuntime = async () => {
      try {
        const baseUrl = await resolveRuntimeBackendBase()
        if (cancelled) return
        setBackendBase(baseUrl)
        const resp = await fetch(`${baseUrl}/api/v1/agent/config/hermes/runtime`, { cache: "no-store" })
        const payload = await resp.json().catch(() => ({}))
        const rt = extractRuntime(payload)
        if (cancelled || !rt) return
        if (rt.dashboard_url) setDashboardUrl(resolveHostUrl(rt.dashboard_url, DEFAULT_DASHBOARD_URL))
      } catch {
        // 已直接挂载本地默认地址，静默忽略
      }
    }
    void syncRuntime()
    return () => {
      cancelled = true
    }
  }, [active])

  return (
    <div
      className={
        active
          ? "absolute inset-0 z-10 bg-card"
          : "pointer-events-none absolute inset-0 -z-10 bg-card opacity-0"
      }
      data-backend-base={backendBase}
    >
      <iframe
        src={dashboardUrl}
        title="Hermes Dashboard"
        className="block h-full w-full border-0 bg-card"
      />
    </div>
  )
}
