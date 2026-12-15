"use client"

import { useEffect, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
const API = "/api/v1/platforms/wechat-mp/login"
type Phase = "idle" | "starting" | "waiting" | "scanned" | "risk_control" | "confirmed" | "expired" | "failed"
type Session = { id: string; qr: string; deadline: number }
type Frame = { width: number; height: number; image: string }
type VerifySaved = (accountId: string) => Promise<boolean>

async function cancelSession(id: string) {
    await fetch(`${API}/cancel?session_id=${encodeURIComponent(id)}`, { method: "POST", keepalive: true }).catch(() => {})
}

export function WechatMpLogin({ verifySaved }: { verifySaved: VerifySaved }) {
    const [phase, setPhase] = useState<Phase>("idle")
    const [session, setSession] = useState<Session | null>(null)
    const [message, setMessage] = useState("")
    const [needsInteraction, setNeedsInteraction] = useState(false)
    const [frame, setFrame] = useState<Frame | null>(null)
    const live = useRef<Session | null>(null)
    const generation = useRef(0)
    const verify = useRef(verifySaved)

    useEffect(() => { verify.current = verifySaved }, [verifySaved])

    function clear() {
        generation.current += 1
        if (live.current) void cancelSession(live.current.id)
        live.current = null
        setSession(null)
        setNeedsInteraction(false)
        setFrame(null)
    }

    useEffect(() => () => {
        generation.current += 1
        if (live.current) void cancelSession(live.current.id)
        live.current = null
    }, [])

    async function start() {
        clear()
        const request = generation.current
        setPhase("starting")
        setMessage("正在获取微信公众平台（订阅号/服务号）二维码…")
        try {
            const response = await fetch(`${API}/start`, {
                method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
            })
            const data = await response.json()
            const id = typeof data.session_id === "string" ? data.session_id : ""
            if (generation.current !== request) {
                if (id) void cancelSession(id)
                return
            }
            if (!response.ok || !id || typeof data.qr_image !== "string" ||
                !/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(data.qr_image) ||
                typeof data.expires_in !== "number" || !Number.isFinite(data.expires_in) || data.expires_in <= 0) {
                if (id) void cancelSession(id)
                throw new Error("暂未取得公众号/服务号二维码，请重试。")
            }
            const next = { id, qr: data.qr_image, deadline: Date.now() + data.expires_in * 1000 }
            live.current = next
            setSession(next)
            setPhase("waiting")
            setMessage("请用有管理权限的微信扫码，支持订阅号与服务号；如名下有多个账号，扫码后可在下方画面直接点选。")
        } catch {
            if (generation.current === request) {
                setPhase("failed")
                setMessage("暂未取得公众号/服务号二维码，请重试。")
            }
        }
    }

    async function handleFrameClick(e: React.MouseEvent<HTMLImageElement>) {
        if (!session) return
        const rect = e.currentTarget.getBoundingClientRect()
        if (!rect.width || !rect.height) return
        const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
        const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height))
        await fetch(`${API}/pointer?session_id=${encodeURIComponent(session.id)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "click", x, y }),
        }).catch(() => {})
    }

    useEffect(() => {
        if (!session || !needsInteraction) {
            setFrame(null)
            return
        }
        let stopped = false
        let timer: ReturnType<typeof setTimeout>
        async function refreshFrame() {
            if (stopped || !session) return
            try {
                const res = await fetch(`${API}/view?session_id=${encodeURIComponent(session.id)}`, { cache: "no-store" })
                if (res.ok) {
                    const data = await res.json()
                    if (!stopped && data?.image) setFrame(data)
                }
            } catch {
                // 忽略单帧失败，下一轮继续
            }
            if (!stopped) timer = setTimeout(refreshFrame, 1200)
        }
        void refreshFrame()
        return () => { stopped = true; clearTimeout(timer) }
    }, [session, needsInteraction])

    useEffect(() => {
        if (!session) return
        let stopped = false
        let timer: ReturnType<typeof setTimeout>
        const controller = new AbortController()
        const current = () => !stopped && live.current === session
        const later = () => { if (current()) timer = setTimeout(poll, 2000) }
        const finish = (next: Phase, text: string) => {
            live.current = null
            setSession(null)
            setNeedsInteraction(false)
            setFrame(null)
            setPhase(next)
            setMessage(text)
        }
        async function poll() {
            if (!current() || !session) return
            if (Date.now() >= session.deadline) {
                void cancelSession(session.id)
                finish("expired", "二维码已过期，请重新获取。")
                return
            }
            try {
                const response = await fetch(`${API}/status?session_id=${encodeURIComponent(session.id)}`, {
                    cache: "no-store", signal: controller.signal,
                })
                if (!response.ok) throw new Error("status unavailable")
                const data = await response.json()
                if (!current()) return
                setNeedsInteraction(Boolean(data.needs_interaction))
                switch (data.status) {
                    case "confirmed": {
                        const id = typeof data.account?.account_id === "string" ? data.account.account_id : ""
                        const typeLabel = typeof data.account?.account_type_label === "string" ? data.account.account_type_label : "微信公众号"
                        if (!id) { finish("failed", "后端未返回保存记录，不能确认绑定。"); return }
                        const found = await verify.current(id).catch(() => false)
                        if (current()) finish("confirmed", found
                            ? `${typeLabel}已绑定，已在账号列表中回读确认。`
                            : `${typeLabel}后台报告已保存，但账号列表暂未回读到，请刷新核对。`)
                        return
                    }
                    case "failed": finish("failed", "公众号/服务号登录或保存未完成，请重新获取二维码。"); return
                    case "expired": finish("expired", "二维码已过期，请重新获取。"); return
                    case "scanned":
                        setPhase("scanned")
                        setMessage(data.message || "已扫码，等待微信确认并保存账号。")
                        break
                    case "risk_control":
                        setPhase("risk_control")
                        setMessage(data.message || "微信要求额外安全验证，请在下方远程画面完成验证。")
                        break
                    default: setPhase("waiting"); setMessage("等待微信扫码确认。")
                }
            } catch {
                if (current()) setMessage("暂时无法读取登录状态，正在重试。")
            }
            later()
        }
        later()
        return () => { stopped = true; clearTimeout(timer); controller.abort() }
    }, [session])

    return (
        <section className="space-y-3 rounded-2xl border border-border p-4" aria-label="微信公众号与服务号扫码登录">
                <p className="text-sm text-muted-foreground">使用微信扫码登录公众号或服务号（与视频号分开），登录后自动识别订阅号/服务号并同步头像与 Cookie。</p>
                {session && phase === "waiting" && !needsInteraction && <img className="mx-auto h-52 w-52" src={session.qr} alt="微信公众号与服务号官方登录二维码" />}
                {session && needsInteraction && (
                    <div className="space-y-2 rounded-xl border border-border p-2">
                        <p className="text-xs text-muted-foreground">直接点击下方画面选择目标公众号/服务号或完成验证：</p>
                        {frame?.image ? (
                            <img
                                src={frame.image}
                                alt="微信公众平台远程登录画面"
                                onClick={(e) => void handleFrameClick(e)}
                                className="w-full cursor-pointer rounded-lg border border-border object-contain"
                            />
                        ) : (
                            <p className="py-8 text-center text-xs text-muted-foreground">正在加载远程页面画面…</p>
                        )}
                    </div>
                )}
                {message && <p className="text-sm text-muted-foreground" role="status">{message}</p>}
                <div className="flex flex-wrap justify-end gap-2">
                    {phase !== "confirmed" && <Button type="button" onClick={() => void start()} disabled={phase === "starting"}>
                        {session || phase === "expired" || phase === "failed" ? "重新获取二维码" : "获取二维码"}
                    </Button>}
                    {session && <Button type="button" variant="outline" onClick={() => { clear(); setPhase("idle"); setMessage("已结束当前扫码会话。") }}>取消扫码</Button>}
                </div>
        </section>
    )
}
