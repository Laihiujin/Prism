"use client"

import { useState } from "react"
import Image from "next/image"
import { History, Loader2, Play, RefreshCw, Trash2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useToast } from "@/components/ui/use-toast"
import { CREATOR_PLATFORM_ICONS, CollectorRunItem } from "../types"

const CRAWL_PLATFORMS = [
  { key: "douyin", label: "抖音" },
  { key: "xiaohongshu", label: "小红书" },
  { key: "bilibili", label: "B站" },
  { key: "channels", label: "视频号" },
] as const

export function CollectorSetupPanel({
  runs,
  loading,
  onRefresh,
}: {
  runs: CollectorRunItem[]
  loading: boolean
  onRefresh: () => void
}) {
  const { toast } = useToast()
  const [crawlingPlatform, setCrawlingPlatform] = useState<string | null>(null)
  const [crawlNotes, setCrawlNotes] = useState<Record<string, string>>({})
  const [selectedRunIds, setSelectedRunIds] = useState<number[]>([])
  const [deletingRuns, setDeletingRuns] = useState(false)

  const allSelected = runs.length > 0 && runs.every((r) => selectedRunIds.includes(r.id))

  const toggleRun = (id: number) => {
    setSelectedRunIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const toggleAllRuns = () => {
    setSelectedRunIds(allSelected ? [] : runs.map((r) => r.id))
  }

  const deleteSingleRun = async (id: number) => {
    setDeletingRuns(true)
    try {
      const res = await fetch(`/api/v1/official-data/runs/${id}`, { method: "DELETE" })
      const json = await res.json().catch(() => null)
      if (!res.ok || !json?.success) throw new Error(json?.error || "删除失败")
      setSelectedRunIds((prev) => prev.filter((x) => x !== id))
      toast({ title: "采集记录已删除" })
      onRefresh()
    } catch (err) {
      toast({ variant: "destructive", title: "删除失败", description: String(err) })
    } finally {
      setDeletingRuns(false)
    }
  }

  const batchDeleteRuns = async () => {
    if (selectedRunIds.length === 0) return
    if (!window.confirm(`确定删除已勾选的 ${selectedRunIds.length} 条采集记录吗？`)) return
    setDeletingRuns(true)
    try {
      const res = await fetch("/api/v1/official-data/runs/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: selectedRunIds }),
      })
      const json = await res.json().catch(() => null)
      if (!res.ok || !json?.success) throw new Error(json?.error || "删除失败")
      toast({ title: `已删除 ${json.data?.deleted ?? selectedRunIds.length} 条采集记录` })
      setSelectedRunIds([])
      onRefresh()
    } catch (err) {
      toast({ variant: "destructive", title: "删除失败", description: String(err) })
    } finally {
      setDeletingRuns(false)
    }
  }

  const clearAllRuns = async () => {
    if (runs.length === 0) return
    if (!window.confirm("确定清空全部采集记录吗？此操作不可撤销。")) return
    setDeletingRuns(true)
    try {
      const res = await fetch("/api/v1/official-data/runs", { method: "DELETE" })
      const json = await res.json().catch(() => null)
      if (!res.ok || !json?.success) throw new Error(json?.error || "清空失败")
      toast({ title: `已清空 ${json.data?.deleted ?? 0} 条采集记录` })
      setSelectedRunIds([])
      onRefresh()
    } catch (err) {
      toast({ variant: "destructive", title: "清空失败", description: String(err) })
    } finally {
      setDeletingRuns(false)
    }
  }

  const triggerCrawl = async (platform: string, label: string) => {
    setCrawlingPlatform(platform)
    setCrawlNotes((prev) => ({ ...prev, [platform]: "采集中…" }))
    try {
      const startRes = await fetch("/api/v1/official-data/crawler/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ platform }),
      })
      const startJson = await startRes.json().catch(() => ({}))
      if (!startRes.ok || startJson?.success === false) {
        throw new Error(startJson?.error || `HTTP ${startRes.status}`)
      }
      const jobId = startJson?.data?.job_id
      if (!jobId) throw new Error("未返回任务号")

      for (let i = 0; i < 45; i++) {
        await new Promise((r) => setTimeout(r, 2000))
        const pollRes = await fetch(`/api/v1/official-data/crawler/status/${encodeURIComponent(jobId)}`, {
          cache: "no-store",
        })
        const pollJson = await pollRes.json().catch(() => ({}))
        const job = pollJson?.data
        if (!job) break
        if (job.status !== "running") {
          const result = job.result || {}
          const okCount = Number(result.success_accounts || 0)
          const failCount = Number(result.failed_accounts || 0)
          const firstErr =
            Array.isArray(result.errors) && result.errors[0]?.error
              ? String(result.errors[0].error)
              : result.error
          if (okCount > 0) {
            const msg = `成功 ${okCount} 个账号${failCount > 0 ? `，失败 ${failCount} 个（${firstErr || ""}）` : ""}`
            setCrawlNotes((prev) => ({ ...prev, [platform]: msg }))
            toast({ title: `${label}采集完成`, description: msg })
            onRefresh()
          } else {
            const msg = firstErr || "未采集到数据，请先检查该平台账号登录状态"
            setCrawlNotes((prev) => ({ ...prev, [platform]: msg }))
            toast({ variant: "destructive", title: `${label}采集未成功`, description: msg })
          }
          return
        }
      }
      setCrawlNotes((prev) => ({ ...prev, [platform]: "任务仍在后台运行，请稍后刷新。" }))
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      setCrawlNotes((prev) => ({ ...prev, [platform]: msg }))
      toast({ variant: "destructive", title: `${label}采集失败`, description: msg })
    } finally {
      setCrawlingPlatform(null)
    }
  }

  return (
    <div className="space-y-4">
      <section className="border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <h2 className="text-xs font-semibold text-foreground">按平台采集</h2>
          <Button
            variant="outline"
            size="sm"
            onClick={onRefresh}
            disabled={loading}
            className="h-7 border-border bg-black text-xs hover:border-border hover:bg-accent"
          >
            <RefreshCw className="mr-1.5 h-3 w-3" />
            刷新
          </Button>
        </div>

        <div className="grid gap-px bg-border sm:grid-cols-2 lg:grid-cols-4">
          {CRAWL_PLATFORMS.map((item) => {
            const busy = crawlingPlatform === item.key
            const note = crawlNotes[item.key]
            return (
              <div key={item.key} className="flex flex-col justify-between gap-3 bg-card p-3.5">
                <div className="space-y-1.5">
                  <div className="flex items-center gap-2">
                    <Image
                      src={CREATOR_PLATFORM_ICONS[item.key]}
                      alt={item.label}
                      width={16}
                      height={16}
                      className="object-contain"
                    />
                    <span className="text-xs font-semibold text-foreground">{item.label}</span>
                  </div>
                  {note && (
                    <p className="border-l-2 border-border pl-2 text-[11px] leading-relaxed text-foreground/80">
                      {note}
                    </p>
                  )}
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={crawlingPlatform !== null}
                  onClick={() => void triggerCrawl(item.key, item.label)}
                  className="h-7 w-full border-border bg-black text-xs hover:border-border hover:bg-accent"
                >
                  {busy ? (
                    <>
                      <Loader2 className="mr-1.5 h-3 w-3 animate-spin" />
                      采集中…
                    </>
                  ) : (
                    <>
                      <Play className="mr-1.5 h-3 w-3" />
                      立即采集
                    </>
                  )}
                </Button>
              </div>
            )
          })}
        </div>
      </section>

      <section className="border border-border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-foreground/70" />
            <h2 className="text-xs font-semibold text-foreground">采集记录</h2>
            <span className="font-terminal text-[11px] text-muted-foreground">{runs.length} 条</span>
          </div>
          <div className="flex items-center gap-2">
            {selectedRunIds.length > 0 && (
              <Button
                variant="destructive"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={deletingRuns}
                onClick={() => void batchDeleteRuns()}
              >
                <Trash2 className="mr-1 h-3 w-3" />
                删除已选 ({selectedRunIds.length})
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              className="h-7 border-border bg-black px-2.5 text-xs text-muted-foreground hover:text-destructive"
              disabled={deletingRuns || runs.length === 0}
              onClick={() => void clearAllRuns()}
            >
              <Trash2 className="mr-1 h-3 w-3" />
              清空采集记录
            </Button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <Table>
            <TableHeader className="bg-black">
              <TableRow className="h-8 border-border hover:bg-transparent">
                <TableHead className="w-9 px-2 text-center">
                  <input
                    type="checkbox"
                    aria-label="全选采集记录"
                    checked={allSelected}
                    onChange={toggleAllRuns}
                    className="h-3.5 w-3.5 cursor-pointer accent-primary"
                  />
                </TableHead>
                <TableHead className="text-[11px] text-muted-foreground">完成时间</TableHead>
                <TableHead className="text-[11px] text-muted-foreground">平台 / 账号</TableHead>
                <TableHead className="text-[11px] text-muted-foreground">作品（新增 / 更新）</TableHead>
                <TableHead className="text-[11px] text-muted-foreground">日报（新增 / 更新）</TableHead>
                <TableHead className="text-[11px] text-muted-foreground">同步数据中心</TableHead>
                <TableHead className="w-16 text-right text-[11px] text-muted-foreground">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {loading ? (
                <TableRow className="border-border hover:bg-transparent">
                  <TableCell colSpan={7} className="h-20 text-center text-xs text-muted-foreground">
                    加载中…
                  </TableCell>
                </TableRow>
              ) : runs.length === 0 ? (
                <TableRow className="border-border hover:bg-transparent">
                  <TableCell colSpan={7} className="h-20 text-center text-xs text-muted-foreground">
                    暂无采集记录
                  </TableCell>
                </TableRow>
              ) : (
                runs.map((run) => (
                  <TableRow key={run.id} className="border-border/70 hover:bg-accent/35">
                    <TableCell className="w-9 px-2 text-center">
                      <input
                        type="checkbox"
                        aria-label={`选择采集记录 ${run.id}`}
                        checked={selectedRunIds.includes(run.id)}
                        onChange={() => toggleRun(run.id)}
                        className="h-3.5 w-3.5 cursor-pointer accent-primary"
                      />
                    </TableCell>
                    <TableCell className="font-terminal text-[11px] tabular-nums text-muted-foreground">
                      {run.finished_at}
                    </TableCell>
                    <TableCell>
                      <span className="text-xs font-medium text-foreground">{run.platform_label}</span>
                      <span className="ml-2 text-xs text-muted-foreground">{run.account_name}</span>
                    </TableCell>
                    <TableCell className="font-terminal text-xs tabular-nums">
                      {run.works_total} 条{" "}
                      <span className="text-muted-foreground">
                        (+{run.works_inserted}/↻{run.works_updated})
                      </span>
                    </TableCell>
                    <TableCell className="font-terminal text-xs tabular-nums">
                      {run.daily_total} 天{" "}
                      <span className="text-muted-foreground">
                        (+{run.daily_inserted}/↻{run.daily_updated})
                      </span>
                    </TableCell>
                    <TableCell className="font-terminal text-xs tabular-nums text-foreground">
                      {run.synced_analytics} 条
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        variant="ghost"
                        size="icon"
                        title="删除该采集记录"
                        disabled={deletingRuns}
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() => void deleteSingleRun(run.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      </section>
    </div>
  )
}
