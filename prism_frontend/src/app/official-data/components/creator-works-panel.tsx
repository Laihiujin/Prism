"use client"

import { useState } from "react"
import Image from "next/image"
import Link from "next/link"
import { ArrowUpRight, ChevronLeft, ChevronRight, Copy, ExternalLink, Eye, Search, Trash2, Video as VideoIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useToast } from "@/components/ui/use-toast"
import { cn } from "@/lib/utils"
import {
  CREATOR_PLATFORM_ICONS,
  CreatorWorkItem,
  formatCompact,
  formatExact,
} from "../types"

const SORT_OPTIONS = [
  { value: "published_at", label: "最新发布" },
  { value: "views", label: "播放/阅读最高" },
  { value: "interactions", label: "总互动最高" },
  { value: "likes", label: "点赞最高" },
  { value: "favorites", label: "收藏最高" },
  { value: "bounce_rate_5s", label: "5秒跳出率最低" },
  { value: "full_play_rate", label: "完播率最高" },
  { value: "cover_ctr", label: "封面点击率最高" },
  { value: "avg_play_time_sec", label: "均播时长最长" },
  { value: "follow_count", label: "作品涨粉最多" },
  { value: "coin_count", label: "B站硬币最多" },
]

function WorkThumb({ src, alt }: { src?: string | null; alt: string }) {
  const [err, setErr] = useState(false)
  if (!src || err) {
    return (
      <div className="flex h-full w-full items-center justify-center bg-black text-muted-foreground/45">
        <VideoIcon className="h-3.5 w-3.5" />
      </div>
    )
  }
  return (
    <img
      src={src}
      alt={alt}
      referrerPolicy="no-referrer"
      onError={() => setErr(true)}
      className="h-full w-full object-cover"
    />
  )
}

export function CreatorWorksPanel({
  works,
  total,
  loading,
  platform,
  search,
  sort,
  onPlatformChange,
  onSearchChange,
  onSortChange,
  hidePlatformFilter = false,
}: {
  works: CreatorWorkItem[]
  total: number
  loading: boolean
  platform: string
  search: string
  sort: string
  onPlatformChange: (p: string) => void
  onSearchChange: (q: string) => void
  onSortChange: (s: string) => void
  hidePlatformFilter?: boolean
}) {
  const { toast } = useToast()
  const [selected, setSelected] = useState<CreatorWorkItem | null>(null)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [deleting, setDeleting] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)

  const totalPages = Math.max(1, Math.ceil(works.length / pageSize))
  const safePage = Math.min(page, totalPages)
  const pagedWorks = works.slice((safePage - 1) * pageSize, safePage * pageSize)
  const allPageSelected = pagedWorks.length > 0 && pagedWorks.every((w) => selectedIds.includes(w.id))

  const toggleWorkSelect = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const toggleAllPage = () => {
    const pageIds = pagedWorks.map((w) => w.id)
    if (allPageSelected) {
      setSelectedIds((prev) => prev.filter((x) => !pageIds.includes(x)))
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...pageIds])))
    }
  }

  const handleBatchDelete = async () => {
    if (selectedIds.length === 0) return
    if (!window.confirm(`确定删除已勾选的 ${selectedIds.length} 条作品记录吗？此操作不可撤销。`)) return
    setDeleting(true)
    try {
      const res = await fetch("/api/v1/official-data/works/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: selectedIds }),
      })
      const json = await res.json().catch(() => null)
      if (!res.ok || !json?.success) throw new Error(json?.error || "删除失败")
      toast({ title: `已删除 ${json.data?.deleted ?? selectedIds.length} 条作品` })
      setSelectedIds([])
      window.location.reload()
    } catch (err) {
      toast({ variant: "destructive", title: "删除失败", description: String(err) })
    } finally {
      setDeleting(false)
    }
  }

  const handleClearWorks = async () => {
    const label = platform && platform !== "all" ? `当前平台 (${platform})` : "全部平台"
    if (!window.confirm(`确定清空 ${label} 的所有官方作品记录吗？此操作不可撤销。`)) return
    setDeleting(true)
    try {
      const q = platform && platform !== "all" ? `?platform=${encodeURIComponent(platform)}` : ""
      const res = await fetch(`/api/v1/official-data/works${q}`, { method: "DELETE" })
      const json = await res.json().catch(() => null)
      if (!res.ok || !json?.success) throw new Error(json?.error || "清空失败")
      toast({ title: `已清空 ${json.data?.deleted ?? 0} 条作品` })
      setSelectedIds([])
      window.location.reload()
    } catch (err) {
      toast({ variant: "destructive", title: "清空失败", description: String(err) })
    } finally {
      setDeleting(false)
    }
  }

  const copyText = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast({ title: `已复制${label}` })
    } catch {
      toast({ variant: "destructive", title: "复制失败" })
    }
  }

  const platformButtons = [
    { key: "all", label: "全部平台" },
    { key: "douyin", label: "抖音" },
    { key: "xiaohongshu", label: "小红书" },
    { key: "bilibili", label: "B站" },
    { key: "channels", label: "视频号" },
    { key: "weibo", label: "微博" },
    { key: "wechat", label: "公众号" },
  ]

  return (
    <section className="border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div>
          <h2 className="font-terminal text-xs font-semibold uppercase tracking-[0.08em] text-foreground">
            创作者中心作品深度明细
          </h2>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            包含视频号真实播放/完播率/均播时长/作品涨粉、B站硬币/弹幕、抖音/小红书可见性与创作者指标
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-terminal text-[11px] tabular-nums text-muted-foreground">
            共 {total.toLocaleString()} 条作品
          </span>
          {selectedIds.length > 0 && (
            <Button
              variant="destructive"
              size="sm"
              className="h-7 px-2.5 text-xs"
              disabled={deleting}
              onClick={() => void handleBatchDelete()}
            >
              <Trash2 className="mr-1 h-3 w-3" />
              删除已选 ({selectedIds.length})
            </Button>
          )}
          <Button
            variant="outline"
            size="sm"
            className="h-7 border-border bg-black px-2.5 text-xs text-muted-foreground hover:text-destructive"
            disabled={deleting || total === 0}
            onClick={() => void handleClearWorks()}
          >
            <Trash2 className="mr-1 h-3 w-3" />
            清空作品
          </Button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/70 bg-black/40 px-4 py-2.5">
        {!hidePlatformFilter ? (
          <div className="flex flex-wrap items-center gap-1">
            {platformButtons.map((p) => (
              <button
                key={p.key}
                type="button"
                onClick={() => onPlatformChange(p.key)}
                className={cn(
                  "flex h-7 items-center gap-1.5 border border-border px-2.5 text-xs transition-colors",
                  platform === p.key
                    ? "bg-primary font-medium text-black hover:bg-primary hover:text-black"
                    : "bg-black text-foreground/75 hover:bg-accent hover:text-foreground"
                )}
              >
                {p.key !== "all" && CREATOR_PLATFORM_ICONS[p.key] && (
                  <Image
                    src={CREATOR_PLATFORM_ICONS[p.key]}
                    alt={p.label}
                    width={12}
                    height={12}
                    className="object-contain"
                  />
                )}
                <span>{p.label}</span>
              </button>
            ))}
          </div>
        ) : (
          <span className="font-terminal text-[11px] text-muted-foreground">
            点击作品行快速预览，或点击右上角箭头进入三级单作品诊断页
          </span>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-56">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="搜索标题 / ID / 账号…"
              className="h-8 border-border bg-black pl-8 text-xs"
            />
          </div>
          <Select value={sort} onValueChange={onSortChange}>
            <SelectTrigger className="h-8 w-36 border-border bg-black text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent className="border-border bg-black text-foreground">
              {SORT_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value} className="text-xs">
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Table */}
      <div className="overflow-x-auto">
        <Table>
          <TableHeader className="bg-black">
            <TableRow className="h-9 border-border hover:bg-transparent">
              <TableHead className="w-9 px-2 text-center">
                <input
                  type="checkbox"
                  aria-label="全选当前页作品"
                  checked={allPageSelected}
                  onChange={toggleAllPage}
                  className="h-3.5 w-3.5 cursor-pointer accent-primary"
                />
              </TableHead>
              <TableHead className="min-w-[200px] font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                作品
              </TableHead>
              <TableHead className="min-w-[96px] font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                平台 / 账号
              </TableHead>
              <TableHead className="w-20 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                播放/阅读
              </TableHead>
              <TableHead className="w-16 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                点赞
              </TableHead>
              <TableHead className="w-16 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                评论
              </TableHead>
              <TableHead className="w-16 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                收藏
              </TableHead>
              <TableHead className="w-16 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                分享
              </TableHead>
              <TableHead className="min-w-[170px] font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                创作者中心深度字段
              </TableHead>
              <TableHead className="w-28 font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                发布时间
              </TableHead>
              <TableHead className="w-14 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                详情
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableRow className="border-border hover:bg-transparent">
                <TableCell colSpan={11} className="h-28 text-center text-xs text-muted-foreground">
                  正在加载创作者中心作品明细…
                </TableCell>
              </TableRow>
            ) : works.length === 0 ? (
              <TableRow className="border-border hover:bg-transparent">
                <TableCell colSpan={11} className="h-28 text-center text-xs text-muted-foreground">
                  暂无作品数据，请先在采集中心同步。
                </TableCell>
              </TableRow>
            ) : (
              pagedWorks.map((work) => {
                const cleanTitle = (work.title || "").replace(/\s+/g, " ").trim() || work.workId
                const deepBadges: string[] = []
                if (work.bounceRate5s !== null && work.bounceRate5s !== undefined) deepBadges.push(`5s跳出 ${work.bounceRate5s}%`)
                if (work.fullPlayRate !== null) deepBadges.push(`完播 ${work.fullPlayRate}%`)
                if (work.coverCtr !== null && work.coverCtr !== undefined) deepBadges.push(`CTR ${work.coverCtr}%`)
                if (work.avgPlayTimeSec !== null) deepBadges.push(`均播 ${work.avgPlayTimeSec}s`)
                if (work.followCount !== null) deepBadges.push(`涨粉 +${work.followCount}`)
                if (work.coinCount !== null) deepBadges.push(`硬币 ${formatCompact(work.coinCount)}`)
                if (work.danmakuCount !== null) deepBadges.push(`弹幕 ${formatCompact(work.danmakuCount)}`)
                if (work.visibility && work.visibility !== "公开") deepBadges.push(work.visibility)

                return (
                  <TableRow
                    key={`${work.id}-${work.workId}`}
                    onClick={() => setSelected(work)}
                    className="h-12 cursor-pointer border-border/70 transition-colors hover:bg-accent/40"
                  >
                    <TableCell
                      className="w-9 px-2 text-center"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <input
                        type="checkbox"
                        aria-label={`选择作品 ${cleanTitle}`}
                        checked={selectedIds.includes(work.id)}
                        onChange={() => toggleWorkSelect(work.id)}
                        className="h-3.5 w-3.5 cursor-pointer accent-primary"
                      />
                    </TableCell>
                    <TableCell className="py-1.5">
                      <div className="flex items-center gap-2.5">
                        <div className="h-8 w-12 shrink-0 overflow-hidden border border-border bg-black">
                          <WorkThumb src={work.coverUrl} alt={cleanTitle} />
                        </div>
                        <div className="min-w-0 max-w-[230px]">
                          <p className="truncate text-xs font-medium text-foreground/95" title={work.title}>
                            {cleanTitle}
                          </p>
                          <p className="truncate font-terminal text-[10px] text-muted-foreground">
                            {work.workId}
                          </p>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="py-1.5">
                      <div className="flex items-center gap-1.5">
                        {CREATOR_PLATFORM_ICONS[work.platform] && (
                          <Image
                            src={CREATOR_PLATFORM_ICONS[work.platform]}
                            alt={work.platformLabel}
                            width={12}
                            height={12}
                            className="object-contain"
                          />
                        )}
                        <span className="text-xs text-foreground">{work.platformLabel}</span>
                      </div>
                      <p className="max-w-[110px] truncate text-[10px] text-muted-foreground">
                        {work.accountName}
                      </p>
                    </TableCell>
                    <TableCell className="text-right font-terminal text-xs font-medium tabular-nums text-foreground">
                      {formatCompact(work.views)}
                    </TableCell>
                    <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                      {formatCompact(work.likes)}
                    </TableCell>
                    <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                      {formatCompact(work.comments)}
                    </TableCell>
                    <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                      {formatCompact(work.favorites)}
                    </TableCell>
                    <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                      {formatCompact(work.shares)}
                    </TableCell>
                    <TableCell>
                      {deepBadges.length > 0 ? (
                        <div className="flex flex-wrap gap-1">
                          {deepBadges.map((b) => (
                            <Badge
                              key={b}
                              variant="outline"
                              className="border-border bg-black px-1.5 py-0 font-terminal text-[10px] font-normal text-foreground/85"
                            >
                              {b}
                            </Badge>
                          ))}
                        </div>
                      ) : (
                        <span className="font-terminal text-[10px] text-muted-foreground">—</span>
                      )}
                    </TableCell>
                    <TableCell className="font-terminal text-[10px] tabular-nums text-muted-foreground">
                      {work.publishedAt ? work.publishedAt.slice(0, 16).replace("T", " ") : "—"}
                    </TableCell>
                    <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex items-center gap-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          title="快速抽屉预览"
                          onClick={() => setSelected(work)}
                          className="h-7 w-7 p-0 text-muted-foreground hover:bg-accent hover:text-foreground"
                        >
                          <Eye className="h-3.5 w-3.5" />
                        </Button>
                        <Link
                          href={`/official-data/${encodeURIComponent(work.platform)}/${encodeURIComponent(work.workId)}`}
                          title="进入三级单作品专业诊断页"
                          className="inline-flex h-7 w-7 items-center justify-center border border-border bg-black text-muted-foreground hover:bg-accent hover:text-foreground"
                        >
                          <ArrowUpRight className="h-3.5 w-3.5" />
                        </Link>
                      </div>
                    </TableCell>
                  </TableRow>
                )
              })
            )}
          </TableBody>
        </Table>
      </div>

      {works.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-black px-4 py-2.5 text-xs text-muted-foreground">
          <div className="flex items-center gap-2 font-terminal text-[11px] tabular-nums">
            <span>
              共 {total} 条（第 {safePage} / {totalPages} 页）
            </span>
            <Select
              value={String(pageSize)}
              onValueChange={(v) => {
                setPageSize(Number(v))
                setPage(1)
              }}
            >
              <SelectTrigger className="h-7 w-24 border-border bg-card text-[11px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="border-border bg-black text-foreground">
                {[10, 20, 50].map((size) => (
                  <SelectItem key={size} value={String(size)} className="text-xs">
                    {size} 条/页
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage <= 1}
              onClick={() => setPage(Math.max(1, safePage - 1))}
              className="h-7 border-border bg-card px-2 text-xs hover:border-border hover:bg-accent disabled:opacity-40"
            >
              <ChevronLeft className="mr-0.5 h-3.5 w-3.5" />
              上一页
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safePage >= totalPages}
              onClick={() => setPage(Math.min(totalPages, safePage + 1))}
              className="h-7 border-border bg-card px-2 text-xs hover:border-border hover:bg-accent disabled:opacity-40"
            >
              下一页
              <ChevronRight className="ml-0.5 h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}

      {/* Deep Detail Drawer */}
      <Sheet open={Boolean(selected)} onOpenChange={(open) => !open && setSelected(null)}>
        <SheetContent
          side="right"
          className="w-[95vw] overflow-y-auto border-border bg-black text-foreground sm:w-[540px] sm:max-w-none"
        >
          {selected && (
            <div className="space-y-4">
              <SheetHeader className="border-b border-border pb-4 text-left">
                <div className="flex items-center gap-2">
                  <Badge variant="outline" className="border-border bg-card text-[11px]">
                    {selected.platformLabel}
                  </Badge>
                  <span className="text-xs text-muted-foreground">{selected.accountName}</span>
                  {selected.visibility && (
                    <Badge variant="outline" className="border-border bg-black text-[10px] text-muted-foreground">
                      {selected.visibility}
                    </Badge>
                  )}
                </div>
                <SheetTitle className="pt-1 text-base leading-snug text-foreground">
                  {(selected.title || "").split("\n")[0] || selected.workId}
                </SheetTitle>
                <SheetDescription className="font-terminal text-[11px] text-muted-foreground">
                  发布时间：{selected.publishedAt ? selected.publishedAt.replace("T", " ").slice(0, 19) : "—"} ·
                  入库更新：{selected.updatedAt}
                </SheetDescription>
              </SheetHeader>

              <div className="grid grid-cols-3 gap-px border border-border bg-border">
                {[
                  { label: "播放 / 阅读", value: formatExact(selected.views) },
                  { label: "点赞", value: formatExact(selected.likes) },
                  { label: "评论", value: formatExact(selected.comments) },
                  { label: "收藏", value: formatExact(selected.favorites) },
                  { label: "分享 / 转发", value: formatExact(selected.shares) },
                  { label: "总互动", value: formatExact(selected.interactions) },
                  {
                    label: "5秒跳出率",
                    value: selected.bounceRate5s !== null && selected.bounceRate5s !== undefined ? `${selected.bounceRate5s}%` : "—",
                  },
                  {
                    label: "5秒完播率",
                    value: selected.completionRate5s !== null && selected.completionRate5s !== undefined ? `${selected.completionRate5s}%` : "—",
                  },
                  {
                    label: "封面点击率 CTR",
                    value: selected.coverCtr !== null && selected.coverCtr !== undefined ? `${selected.coverCtr}%` : "—",
                  },
                  {
                    label: "完播率",
                    value: selected.fullPlayRate !== null ? `${selected.fullPlayRate}%` : "—",
                  },
                  {
                    label: "平均播放时长",
                    value: selected.avgPlayTimeSec !== null ? `${selected.avgPlayTimeSec}s` : "—",
                  },
                  {
                    label: "作品涨粉",
                    value: selected.followCount !== null ? `+${formatExact(selected.followCount)}` : "—",
                  },
                  { label: "B站硬币", value: formatExact(selected.coinCount) },
                  { label: "B站弹幕", value: formatExact(selected.danmakuCount) },
                  {
                    label: "视频时长",
                    value: selected.duration !== null ? `${selected.duration}s` : "—",
                  },
                ].map((cell) => (
                  <div key={cell.label} className="bg-card px-3 py-2.5">
                    <div className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                      {cell.label}
                    </div>
                    <div className="mt-1 font-terminal text-sm font-semibold tabular-nums text-foreground">
                      {cell.value}
                    </div>
                  </div>
                ))}
              </div>

              <div className="space-y-1.5 border border-border bg-card p-3">
                <div className="flex items-center justify-between">
                  <span className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                    完整文案
                  </span>
                  <button
                    type="button"
                    onClick={() => void copyText("文案", selected.title || "")}
                    className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                  >
                    <Copy className="h-3 w-3" />
                    复制
                  </button>
                </div>
                <p className="whitespace-pre-wrap break-words text-xs leading-relaxed text-foreground/90">
                  {selected.title || "（无文案）"}
                </p>
              </div>

              {selected.extraMetrics && Object.keys(selected.extraMetrics).length > 0 && (
                <div className="space-y-1.5 border border-border bg-card p-3">
                  <span className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                    创作者中心原始扩展字段 (extraMetrics)
                  </span>
                  <pre className="overflow-x-auto bg-black p-2.5 font-terminal text-[11px] text-foreground/85">
                    {JSON.stringify(selected.extraMetrics, null, 2)}
                  </pre>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                <Button asChild size="sm" className="h-8 bg-primary text-xs font-medium text-black">
                  <Link href={`/official-data/${encodeURIComponent(selected.platform)}/${encodeURIComponent(selected.workId)}`}>
                    打开完整专业诊断页
                    <ArrowUpRight className="ml-1.5 h-3.5 w-3.5" />
                  </Link>
                </Button>
                {selected.workUrl && (
                  <Button asChild variant="outline" size="sm" className="h-8 border-border bg-black text-xs hover:border-border hover:bg-accent">
                    <a href={selected.workUrl} target="_blank" rel="noopener noreferrer">
                      打开原作品
                      <ExternalLink className="ml-1.5 h-3.5 w-3.5" />
                    </a>
                  </Button>
                )}
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void copyText("作品 ID", selected.workId)}
                  className="h-8 border-border bg-black text-xs hover:border-border hover:bg-accent"
                >
                  <Copy className="mr-1.5 h-3.5 w-3.5" />
                  复制作品 ID
                </Button>
              </div>
            </div>
          )}
        </SheetContent>
      </Sheet>
    </section>
  )
}
