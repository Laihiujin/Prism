"use client"

import { useEffect, useState } from "react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"

type Profile = { provider: string | null; model: string | null }
type Inventory = {
  dashboard: Profile
  hermes_bots: (Profile & { slot: number })[]
  prokbot: { bridge_mapping_count: number | null }
}

export function BotModelStatusCard() {
  const [state, setState] = useState<Inventory | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const request = new AbortController()
    fetch("/api/v1/agent/config/bot-model-status", { cache: "no-store", signal: request.signal })
      .then(async response => {
        if (!response.ok) throw new Error("Request failed")
        const payload = await response.json()
        if (!payload?.success || !Array.isArray(payload?.data?.hermes_bots)) throw new Error("Invalid response")
        setState(payload.data)
      }).catch(() => { if (!request.signal.aborted) setFailed(true) })
    return () => request.abort()
  }, [])

  const rows = state ? [
    { name: "Hermes Dashboard", ...state.dashboard },
    ...state.hermes_bots.map(bot => ({ name: `Hermes Bot ${bot.slot}`, ...bot })),
  ] : []
  return <Card>
    <CardHeader><CardTitle>Bot 模型配置状态</CardTitle></CardHeader>
    <CardContent className="space-y-3 text-sm">
      <p className="text-muted-foreground">显示各配置文件声明的模型，不读取密钥，也不代表已经通过模型请求验证。</p>
      {!state ? <p role="status">{failed ? "暂时无法读取 Bot 模型状态。" : "正在读取…"}</p> :
        <ul className="space-y-2">
          {rows.map(row => <li key={row.name}><span className="font-medium">{row.name}：</span>{[row.provider, row.model].filter(Boolean).join(" / ") || "未确认"}</li>)}
          <li><span className="font-medium">ProkBot：</span>模型由 ProkBot Host 管理
            {state.prokbot.bridge_mapping_count !== null ? `；桥接映射 ${state.prokbot.bridge_mapping_count} 个` : ""}，这里不修改它。</li>
        </ul>}
    </CardContent>
  </Card>
}
