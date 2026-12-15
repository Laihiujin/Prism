"use client"

import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { backendBaseUrl } from "@/lib/env"

type Platform = "douyin" | "bilibili"
type Account = { id: string; name?: string; platform: string }
const MODULES = {
    bilibili: ["标题 / 分区 / 标签 / 简介", "创作声明 / 参与话题", "定时发布 / 加入合集", "商业推广 / 更多设置", "存草稿 / 立即投稿"],
    douyin: ["标题 / 话题 / 封面", "自主声明 / 合集 / 定时发布", "商品 / 小程序等挂载", "商业化与营销设置", "存草稿 / 发布"],
}

export function CreatorPublishModule({ platform, selectedAccountIds }: { platform: Platform; selectedAccountIds?: string[] }) {
    const [chosen, setChosen] = useState("")
    const [busy, setBusy] = useState(false)
    const [message, setMessage] = useState("")
    const { data, isLoading, isError } = useQuery({
        queryKey: ["creator-publish-accounts"],
        queryFn: async (): Promise<Account[]> => {
            const response = await fetch("/api/accounts?limit=1000")
            if (!response.ok) throw new Error("账号加载失败")
            const payload = await response.json()
            const list = Array.isArray(payload) ? payload : payload.data ?? payload.items
            if (!Array.isArray(list)) throw new Error("账号列表格式错误")
            return list.map(account => ({ ...account, id: String(account.id ?? account.account_id) }))
        },
    })
    const accounts = (data || []).filter(account => account.platform === platform &&
        (!selectedAccountIds || selectedAccountIds.includes(account.id)))
    const accountId = accounts.some(account => account.id === chosen) ? chosen : accounts.length === 1 ? accounts[0].id : ""
    const open = async () => {
        if (!accountId || busy) return
        setBusy(true)
        setMessage("")
        try {
            const response = await fetch(`${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(accountId)}/creator-center/open?view=publish`, { method: "POST" })
            const result = await response.json()
            if (!response.ok || !result.success || !result.data?.session_id) throw new Error(result.detail || result.message || "打开投稿页失败，请检查该账号登录状态")
            sessionStorage.setItem("prism-active-browser", JSON.stringify({ id: result.data.session_id, platform, kind: "creator" }))
            window.dispatchEvent(new Event("prism-browser-open"))
            setMessage("已连接该账号的原生投稿页。商业化选项是否可用，以平台实际页面为准。")
        } catch (error) {
            setMessage(error instanceof Error ? error.message : "连接失败")
        } finally {
            setBusy(false)
        }
    }
    return <section className="space-y-3 border border-border bg-card/20 p-4" aria-label={`${platform === "bilibili" ? "B站" : "抖音"}原生投稿模块`}>
        <h4 className="text-sm font-medium">原生投稿与账号专属选项</h4>
        <p className="text-xs text-muted-foreground">基础投稿项与商业化权限分开处理。普通账号不会被强行启用商业化功能；登录后由平台显示该账号实际可用的模块。</p>
        <ul className="grid gap-2 text-xs sm:grid-cols-2">{MODULES[platform].map(item => <li key={item} className="border border-border px-3 py-2">{item}</li>)}</ul>
        <label className="block space-y-1 text-xs">
            <span>使用账号</span>
            <select aria-label="原生投稿账号" className="h-9 w-full border border-border bg-background px-2" value={accountId} onChange={event => { setChosen(event.target.value); setMessage("") }} disabled={busy || isLoading}>
                <option value="">{isLoading ? "正在加载账号…" : isError ? "账号加载失败" : accounts.length ? "请选择账号" : "请先选择该平台账号"}</option>
                {accounts.map(account => <option key={account.id} value={account.id}>{account.name || account.id}</option>)}
            </select>
        </label>
        <Button type="button" variant="outline" disabled={!accountId || busy} onClick={open}>{busy ? "正在连接账号投稿页…" : "打开该账号的原生投稿模块"}</Button>
        <p className="text-xs text-muted-foreground">使用该账号已有登录态，无需粘贴 Cookie。此入口为独立原生投稿，不自动带入矩阵素材或配置；草稿、商业推广与最终投稿均需你在原生页面确认。通用自动发布保持原流程，不受此入口影响。</p>
        {message && <p role="status" className="text-xs">{message}</p>}
    </section>
}
