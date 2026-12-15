"use client"

import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { isModuleVisible } from "@/lib/module-visibility"

type Group = { readonly label: string; readonly platforms: readonly (readonly [string, string])[] }
type Category = "sentiment" | "commercial"

const ALL_GROUPS: Record<Category, Group> = {
  sentiment: { label: "舆情记录（可恢复）", platforms: [
    ["douyin", "抖音"], ["xiaohongshu", "小红书"], ["bilibili", "B站"], ["kuaishou", "快手"],
  ] },
  commercial: { label: "商业采集快照（不可恢复）", platforms: [
    ["douyin_juliang", "巨量引擎"], ["xingtu", "巨量星图"],
    ["xiaohongshu_pgy", "小红书蒲公英"], ["bilibili_huahuo", "B站花火"],
  ] },
}

/** 舆情分类默认隐藏（见 lib/module-visibility）；隐藏时默认选商业采集快照。 */
const GROUPS: Record<Category, Group> = {
  sentiment: ALL_GROUPS.sentiment,
  commercial: ALL_GROUPS.commercial,
}
const VISIBLE_CATEGORIES: readonly Category[] = isModuleVisible("sentiment")
  ? ["sentiment", "commercial"]
  : ["commercial"]

type Workspace = { id: string; name: string; restart_required: boolean }

const DEFAULT_CATEGORY: Category = VISIBLE_CATEGORIES[0] ?? "commercial"

async function request<T>(path: string, method = "GET"): Promise<T> {
  const response = await fetch(`/api/v1/${path}`, { method, cache: "no-store" })
  const result = await response.json().catch(() => null)
  if (!response.ok || !result?.success) {
    throw new Error(result?.error || `请求失败（HTTP ${response.status}）`)
  }
  return (result.data ?? result) as T
}

export function DataCleanupCard() {
  const [category, setCategory] = useState<Category>(DEFAULT_CATEGORY)
  const [platform, setPlatform] = useState("")
  const [preview, setPreview] = useState<{ workspace: Workspace; count: number } | null>(null)
  const [confirm, setConfirm] = useState("")
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState("")
  const isTrash = category === "sentiment"
  const phrase = isTrash ? "移入回收站" : "永久清空"
  const query = new URLSearchParams({ platform }).toString()
  const platformLabel = GROUPS[category].platforms.find(([value]) => value === platform)?.[1]

  function reset() {
    setPreview(null)
    setConfirm("")
    setMessage("")
  }

  async function inspect() {
    reset()
    setBusy(true)
    try {
      const workspace = await request<Workspace>("workspaces/current")
      if (!workspace.id || workspace.restart_required) throw new Error("工作区还未生效，不能清理")
      const path = isTrash ? `sentiment/items?${query}&page_size=1` : `official-data/history-cleanup-preview?${query}`
      const { total } = await request<{ total: number }>(path)
      if (!Number.isSafeInteger(total) || total < 0) throw new Error("无法确认受影响条数")
      const current = await request<Workspace>("workspaces/current")
      if (current.id !== workspace.id || current.restart_required) throw new Error("工作区已切换，请重新预览")
      setPreview({ workspace, count: total })
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "预览失败")
    } finally {
      setBusy(false)
    }
  }

  async function execute() {
    if (busy || !preview?.count || confirm !== phrase || !platformLabel) return
    setBusy(true)
    try {
      const current = await request<Workspace>("workspaces/current")
      if (current.id !== preview.workspace.id || current.restart_required) throw new Error("工作区已切换，请重新预览")
      const path = isTrash ? "sentiment/items/trash-platform" : "official-data/history-cleanup"
      const result = await request<{ trashed?: number; deleted?: number }>(
        `${path}?${query}&expected_count=${preview.count}`, isTrash ? "POST" : "DELETE",
      )
      setMessage(isTrash
        ? `已移入回收站 ${result.trashed} 条；可在舆情控制中台恢复。`
        : `已永久清空 ${result.deleted} 条商业采集快照。`)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "清理失败")
    } finally {
      setPreview(null)
      setConfirm("")
      setBusy(false)
    }
  }

  return (
    <Card className="border-border/70 bg-transparent">
      <CardHeader>
        <CardTitle>数据中台清理</CardTitle>
        <CardDescription>按类别和平台处理当前工作区数据。不影响平台原帖、评论、账号或登录状态。</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <Label htmlFor="cleanup-group">数据类别</Label>
            <select id="cleanup-group" className="block h-9 rounded-md border bg-background px-2 text-sm" value={category}
              disabled={busy} onChange={(event) => { setCategory(event.target.value as Category); setPlatform(""); reset() }}>
              {VISIBLE_CATEGORIES.map((value) => <option key={value} value={value}>{GROUPS[value].label}</option>)}
            </select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="cleanup-platform">平台</Label>
            <select id="cleanup-platform" className="block h-9 rounded-md border bg-background px-2 text-sm" value={platform}
              disabled={busy} onChange={(event) => { setPlatform(event.target.value); reset() }}>
              <option value="">选择具体平台</option>
              {GROUPS[category].platforms.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>
          <Button variant="outline" disabled={!platformLabel || busy} onClick={() => void inspect()}>预览影响条数</Button>
        </div>
        {preview && (
          <div className="space-y-2 rounded-md border p-3 text-sm">
            <p>工作区「{preview.workspace.name}」 · {platformLabel} · {preview.count} 条</p>
            {preview.count > 0 && <>
              <Label htmlFor="cleanup-confirm">请输入「{phrase}」确认</Label>
              <div className="flex flex-wrap gap-2">
                <Input id="cleanup-confirm" className="max-w-56" autoComplete="off" value={confirm}
                  disabled={busy} onChange={(event) => setConfirm(event.target.value)} />
                <Button variant={isTrash ? "outline" : "destructive"} disabled={busy || confirm !== phrase}
                  onClick={() => void execute()}>{phrase}</Button>
              </div>
            </>}
          </div>
        )}
        {message && <p role="status" className="text-sm">{message}</p>}
      </CardContent>
    </Card>
  )
}
