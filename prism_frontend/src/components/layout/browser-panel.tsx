"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import Link from "next/link"
import { Monitor, X, RefreshCw, Trash2 } from "lucide-react"
import { BrowserViewport } from "@/components/account/remote-login-view"
import { isLanHost, isLanUrl } from "@/lib/lan-host"
import { backendBaseUrl } from "@/lib/env"

type LoginSession = { id: string; platform?: string; kind?: string; name?: string; accountId?: string }
const platformNames: Record<string, string> = {
  douyin: "抖音", kuaishou: "快手", xiaohongshu: "小红书", bilibili: "B站", tencent: "视频号", channels: "视频号",
  tiktok: "TikTok", youtube: "YouTube", twitter: "推特",
  "1": "小红书", "2": "视频号", "3": "抖音", "4": "快手", "5": "B站", "6": "TikTok", "7": "YouTube", "9": "推特",
}
const STORE_KEY = "prism-browser-sessions"
const DEFAULT_PANEL_WIDTH = 760
const MIN_PANEL_WIDTH = 360

function clampPanelWidth(width: number, viewportWidth: number) {
  return Math.max(Math.min(MIN_PANEL_WIDTH, viewportWidth), Math.min(width, viewportWidth))
}
const labelOf = (s: LoginSession) =>
  `${platformNames[s.platform || ""] || s.platform || "浏览器"}${s.name ? ` · ${s.name}` : ""}${s.kind === "creator" ? "" : "（登录）"}`

// 桌面入口用 /lib/lan-host 的规则：必须和后端 remote_desktop.is_lan_host 一致，
// 否则后端把入口换成调用方实际使用的局域网主机时，前端会把 VNC 入口整行丢掉。

// 通知后端结束会话（登录会话或创作者中心浏览器），失败也从列表里移除
async function closeRemote(id: string) {
  try {
    await fetch(`${backendBaseUrl}/api/v1/auth/sessions/${encodeURIComponent(id)}`, { method: "DELETE" })
  } catch { /* 后端不可达时仍移除本地记录 */ }
}

export function BrowserPanel() {
  const [open, setOpen] = useState(false)
  const [panelWidth, setPanelWidth] = useState(DEFAULT_PANEL_WIDTH)
  const [viewportWidth, setViewportWidth] = useState(DEFAULT_PANEL_WIDTH)
  const [resizing, setResizing] = useState(false)
  const resizeOrigin = useRef<{ id: number; x: number; width: number } | null>(null)
  const visibleWidth = clampPanelWidth(panelWidth, viewportWidth)

  useEffect(() => {
    const measure = () => setViewportWidth(window.innerWidth)
    measure()
    window.addEventListener("resize", measure)
    return () => window.removeEventListener("resize", measure)
  }, [])

  const finishResize = (pointerId: number) => {
    if (resizeOrigin.current?.id !== pointerId) return
    resizeOrigin.current = null
    setResizing(false)
  }
  const [desktopUrl, setDesktopUrl] = useState("")
  const [viaCmsProxy, setViaCmsProxy] = useState(false)
  const [botDesktop, setBotDesktop] = useState(0)
  const botDesktopUrl = botDesktop
    ? viaCmsProxy
      ? `/_vnc/bot-${botDesktop}/vnc.html?autoconnect=1&resize=scale&path=_vnc/bot-${botDesktop}/websockify`
      : `http://127.0.0.1:${16180 + botDesktop}/vnc.html?autoconnect=1&resize=scale`
    : ""
  const loopbackViewer = typeof window !== "undefined" && ["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname)
  const canSwitchBotDesktop = viaCmsProxy || loopbackViewer
  const [showDesktop, setShowDesktop] = useState(false)
  const [sessions, setSessions] = useState<LoginSession[]>([])
  const [selectedId, setSelectedId] = useState("")
  const [generation, setGeneration] = useState(0)
  const session = sessions.find(item => item.id === selectedId) || sessions[0] || null

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    let attempt = 0
    let disposed = false

    // 只有回环/局域网页面才推断不鉴权的桌面；公网部署不能这样猜。
    // 推断放在异步回调里（而不是 effect 体里同步 setState），避免级联渲染。
    const deduced = () => {
      // 只要求页面本身来自本机/局域网；不要按端口白名单判断。
      // 之前只认 23000/23001/8441，从局域网 3000 端口（Windows 端口转发）访问时
      // 推导结果为空，桌面入口整块消失。
      const host = window.location.hostname
      if (!isLanHost(host)) return ""
      // 局域网访问者不能用他们自己的 127.0.0.1，要沿用当前页面的主机名。
      const family = ["127.0.0.1", "localhost", "::1", "[::1]"].includes(host) ? "127.0.0.1" : host
      return `http://${family}:16080/vnc.html?autoconnect=1&resize=scale`
    }

    // 后端重启（Docker 重建、热重载）期间这个接口会失败。原来只在挂载时取一次，
    // 失败后 desktopUrl 永远是空，VNC 桌面就「不见了」且不会自愈；这里退避重试。
    const load = () => {
      const host = window.location.hostname
      // 公网或经由 CMS 网关访问时，优先走同源 /_vnc/* 反代（HTTPS/WSS 同源透传，避免 127.0.0.1 失效）
      const tryCmsProxy = () =>
        fetch("/_vnc/shared/vnc.html", { method: "HEAD", signal: controller.signal, cache: "no-store" })
          .then(r => {
            if (disposed) return false
            if (r.ok) {
              setViaCmsProxy(true)
              setDesktopUrl("/_vnc/shared/vnc.html?autoconnect=1&resize=scale&path=_vnc/shared/websockify")
              return true
            }
            return false
          })
          .catch(() => false)

      void (async () => {
        if (!isLanHost(host)) {
          const proxied = await tryCmsProxy()
          if (proxied || disposed) return
        }
        try {
          const r = await fetch(backendBaseUrl + "/api/v1/system/remote-desktop", { signal: controller.signal, cache: "no-store" })
          const x = r.ok ? await r.json() : null
          if (disposed) return
          if (isLanHost(host) && x?.data?.enabled && isLanUrl(x.data.url)) {
            setViaCmsProxy(false)
            setDesktopUrl(new URL(x.data.url).href)
            return
          }
          const proxied = await tryCmsProxy()
          if (proxied || disposed) return
          const fallback = deduced()
          setDesktopUrl(fallback)
          if (!fallback) schedule()
        } catch {
          if (disposed) return
          const proxied = await tryCmsProxy()
          if (proxied || disposed) return
          setDesktopUrl(current => current || deduced())
          schedule()
        }
      })()
    }

    const schedule = () => {
      if (disposed || timer) return
      attempt += 1
      if (attempt > 8) return
      timer = setTimeout(() => { timer = undefined; load() }, Math.min(1000 * attempt, 8000))
    }

    load()
    return () => {
      disposed = true
      if (timer) clearTimeout(timer)
      controller.abort()
    }
  }, [open])

  const save = useCallback((list: LoginSession[]) => {
    sessionStorage.setItem(STORE_KEY, JSON.stringify(list))
    setSessions(list)
  }, [])

  useEffect(() => {
    const sync = () => {
      try {
        const saved = JSON.parse(sessionStorage.getItem(STORE_KEY) || "[]")
        let known: LoginSession[] = Array.isArray(saved) ? saved.filter(item => typeof item?.id === "string" && item.id) : []
        const raw = sessionStorage.getItem("prism-active-browser") || sessionStorage.getItem("prism-active-login")
        const parsed: LoginSession | null = raw ? JSON.parse(raw) : null
        if (typeof parsed?.id === "string" && parsed.id && !known.some(item => item.id === parsed.id)) {
          // 同一账号重复打开创作者中心时，关掉旧会话，只保留最新的
          if (parsed.accountId) {
            const stale = known.filter(item => item.accountId === parsed.accountId)
            stale.forEach(item => void closeRemote(item.id))
            known = known.filter(item => item.accountId !== parsed.accountId)
          }
          known.push(parsed)
        }
        sessionStorage.setItem(STORE_KEY, JSON.stringify(known))
        setSessions(known)
        setSelectedId(current => current && known.some(item => item.id === current) ? current : parsed?.id || known[0]?.id || "")
      } catch { /* An unavailable or invalid session is shown as an empty panel. */ }
    }
    sync()
    window.addEventListener("prism-browser-open", sync)
    const timer = setInterval(sync, 1000)
    window.addEventListener("storage", sync)
    return () => { clearInterval(timer); window.removeEventListener("storage", sync); window.removeEventListener("prism-browser-open", sync) }
  }, [])

  const removeSession = useCallback((id: string) => {
    for (const key of ["prism-active-browser", "prism-active-login"]) {
      try { if (JSON.parse(sessionStorage.getItem(key) || "null")?.id === id) sessionStorage.removeItem(key) } catch { sessionStorage.removeItem(key) }
    }
    const list = (JSON.parse(sessionStorage.getItem(STORE_KEY) || "[]") as LoginSession[]).filter(item => item.id !== id)
    save(list)
    setSelectedId(current => (current === id ? list[0]?.id || "" : current))
  }, [save])

  const endSession = useCallback(async (id: string) => {
    await closeRemote(id)
    removeSession(id)
  }, [removeSession])

  const endAll = useCallback(async () => {
    const list = JSON.parse(sessionStorage.getItem(STORE_KEY) || "[]") as LoginSession[]
    await Promise.all(list.map(item => closeRemote(item.id)))
    sessionStorage.removeItem("prism-active-browser")
    sessionStorage.removeItem("prism-active-login")
    save([])
    setSelectedId("")
  }, [save])

  return <>
    {!open && <button type="button" onClick={() => setOpen(true)} aria-label="打开浏览器面板" style={{ pointerEvents: "auto" }}
      className="fixed right-0 top-1/2 z-[70] flex items-center gap-2 rounded-l-lg border border-r-0 border-border bg-background px-3 py-3 text-sm shadow-lg hover:bg-accent">
      <Monitor className="h-4 w-4" />浏览器
      {sessions.length > 0 && <span className="rounded-full bg-green-500 px-1.5 text-[10px] leading-4 text-black" aria-label={`${sessions.length} 个浏览器会话`}>{sessions.length}</span>}
    </button>}
    {open && <aside aria-label="远程浏览器面板" style={{ pointerEvents: "auto", width: visibleWidth }}
      className={`fixed inset-y-0 right-0 z-[80] flex max-w-full flex-col border-l border-border bg-background shadow-2xl ${resizing ? "cursor-col-resize select-none [&_iframe]:pointer-events-none" : ""}`}>
      <div role="separator" aria-label="调整浏览器面板宽度" aria-orientation="vertical"
        aria-valuenow={Math.round(visibleWidth)} aria-valuemin={Math.min(MIN_PANEL_WIDTH, viewportWidth)}
        aria-valuemax={viewportWidth} tabIndex={0}
        className="group absolute inset-y-0 left-0 z-10 flex w-3 touch-none cursor-col-resize items-center justify-center outline-none"
        onPointerDown={(event) => {
          if (event.button !== 0 || !event.isPrimary) return
          event.preventDefault()
          event.currentTarget.focus()
          event.currentTarget.setPointerCapture(event.pointerId)
          resizeOrigin.current = { id: event.pointerId, x: event.clientX, width: visibleWidth }
          setResizing(true)
        }}
        onPointerMove={(event) => {
          const origin = resizeOrigin.current
          if (origin?.id === event.pointerId)
            setPanelWidth(clampPanelWidth(origin.width + origin.x - event.clientX, window.innerWidth))
        }}
        onPointerUp={(event) => finishResize(event.pointerId)}
        onPointerCancel={(event) => finishResize(event.pointerId)}
        onLostPointerCapture={(event) => finishResize(event.pointerId)}
        onKeyDown={(event) => {
          const step = event.shiftKey ? 64 : 24
          const next = event.key === "ArrowLeft" ? visibleWidth + step
            : event.key === "ArrowRight" ? visibleWidth - step
            : event.key === "Home" ? MIN_PANEL_WIDTH
            : event.key === "End" ? viewportWidth : undefined
          if (next === undefined) return
          event.preventDefault()
          setPanelWidth(clampPanelWidth(next, viewportWidth))
        }}>
        <span aria-hidden="true" className="h-10 w-1 rounded-full bg-muted-foreground/40 group-hover:bg-muted-foreground group-focus-visible:bg-foreground" />
      </div>
      <header className="flex shrink-0 items-center justify-between gap-2 border-b border-border p-4">
        <div className="flex min-w-0 items-center gap-2">
          <Monitor className="h-4 w-4 shrink-0" />
          <h2 className="text-sm font-semibold">浏览器</h2>
          {sessions.length > 0 && <span className="shrink-0 text-xs text-muted-foreground">{sessions.length} 个会话</span>}
        </div>
        <button type="button" onClick={() => setOpen(false)} aria-label="关闭浏览器面板"
          className="shrink-0 rounded p-2 hover:bg-accent"><X className="h-4 w-4" /></button>
      </header>
      {desktopUrl && <div role="group" aria-label="浏览器视图" className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2">
        {session ? <div className="flex flex-wrap gap-1">
          <button type="button" onClick={() => setShowDesktop(false)} aria-pressed={!showDesktop}
            className="rounded border border-border px-2 py-1 text-xs hover:bg-accent aria-pressed:bg-accent">账号会话</button>
          <button type="button" onClick={() => setShowDesktop(true)} aria-pressed={showDesktop}
            className="rounded border border-border px-2 py-1 text-xs hover:bg-accent aria-pressed:bg-accent">VNC 桌面</button>
        </div> : <span className="text-xs text-muted-foreground">VNC 桌面</span>}
        <a href={botDesktopUrl || desktopUrl} target="_blank" rel="noopener noreferrer"
          className="rounded border border-border px-2 py-1 text-xs hover:bg-accent">独立打开 VNC</a>
      </div>}
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {session && !(showDesktop && desktopUrl) ? <>
          {sessions.length > 1 && <div className="flex flex-wrap gap-2" aria-label="浏览器会话列表">{sessions.map(item =>
            <div key={item.id} className={`flex items-center rounded border border-border text-xs ${item.id === session.id ? "bg-accent" : ""}`}>
              <button type="button" aria-pressed={item.id === session.id} onClick={() => { setSelectedId(item.id); setGeneration(value => value + 1) }} className="max-w-[180px] truncate py-1 pl-3 pr-1">{labelOf(item)}</button>
              <button type="button" aria-label={`结束 ${labelOf(item)}`} onClick={() => void endSession(item.id)} className="px-1.5 py-1 text-muted-foreground hover:text-destructive"><X className="h-3 w-3" /></button>
            </div>)}
          </div>}
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <div className="flex min-w-0 items-center gap-2"><span className="h-2 w-2 shrink-0 rounded-full bg-green-500" /><span className="truncate">{labelOf(session)} · {session.kind === "creator" ? "创作者中心" : "登录会话"}</span></div>
            <div role="group" aria-label="会话操作" className="flex flex-wrap items-center gap-2">
              {sessions.length > 1 && <button type="button" onClick={() => void endAll()} className="flex items-center gap-1 rounded px-2 py-1 text-xs text-destructive hover:bg-accent"><Trash2 className="h-3.5 w-3.5" />全部结束</button>}
              <button type="button" onClick={() => setGeneration(value => value + 1)} aria-label="重新连接浏览器"
                className="rounded p-2 hover:bg-accent"><RefreshCw className="h-4 w-4" /></button>
              <button type="button" onClick={() => void endSession(session.id)} className="rounded border border-border px-3 py-1 text-xs text-destructive hover:bg-accent">结束此会话</button>
            </div>
          </div>
          <BrowserViewport key={`${session.id}:${generation}`} sessionId={session.id} />
          <p className="text-xs text-muted-foreground">「结束此会话」会关闭后台对应的浏览器；仅关闭面板不会结束会话。</p>
        </> : desktopUrl ? <section className="space-y-3" aria-label="Docker 远程桌面">
          {canSwitchBotDesktop && <div role="group" aria-label="选择内置电脑" className="flex flex-wrap gap-1">
            {[0, 1, 2, 3, 4].map(slot => <button key={slot} type="button" aria-pressed={botDesktop === slot}
              onClick={() => setBotDesktop(slot)} className="rounded border border-border px-2 py-1 text-xs hover:bg-accent aria-pressed:bg-accent">
              {slot === 0 ? "Prism 共享电脑" : `Hermes ${slot} 内置电脑`}
            </button>)}
          </div>}
          <p className="text-xs text-muted-foreground">{botDesktop ? `Hermes ${botDesktop} 的独立桌面${viaCmsProxy ? "（已通过公网网关同源加密透传）" : "，仅限此电脑访问"}。` : "这是 Docker 共享桌面；可操作已打开的窗口。切换视图不会结束账号会话。"}</p>
          <iframe title={botDesktop ? `Hermes ${botDesktop} 内置电脑` : "Docker 远程桌面"} src={botDesktopUrl || desktopUrl} allow="clipboard-read; clipboard-write; fullscreen"
            className="h-[70vh] min-h-72 w-full rounded border border-border bg-black" />
        </section> : <div className="flex min-h-64 flex-col items-center justify-center gap-3 text-center">
          <Monitor className="h-9 w-9 text-muted-foreground" />
          <p className="text-sm font-medium">暂无已连接的浏览器</p>
          <p className="text-xs text-muted-foreground">在账号管理打开创作者中心，或开始扫码、短信登录后，画面会显示在这里。</p>
          <Link href="/account" onClick={() => setOpen(false)} className="rounded border border-border px-4 py-2 text-sm hover:bg-accent">前往账号管理</Link>
        </div>}
      </div>
    </aside>}
  </>
}
