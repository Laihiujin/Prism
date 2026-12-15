"use client"

import { useMemo, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  Copy,
  ExternalLink,
  Eye,
  Search,
  SlidersHorizontal,
  Video as VideoIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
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
import { VideoAnalytics } from "../types"
import {
  formatCompactNumber,
  formatDateTimeLabel,
  formatExactNumber,
  getPlatformMeta,
  hasNumericMetric,
  parsePublishDate,
  videoEngagementRate,
  videoInteractions,
} from "../lib/analytics-metrics"

interface VideoDataTableProps {
  data: VideoAnalytics[]
  isLoading: boolean
  selectedVideo: VideoAnalytics | null
  onSelectVideo: (video: VideoAnalytics | null) => void
}

type SortKey = "playCount" | "likeCount" | "commentCount" | "collectCount" | "shareCount" | "interactions" | "publishDate"

type SortConfig = {
  key: SortKey
  direction: "asc" | "desc"
}

function SortIcon({ column, sortConfig }: { column: SortKey; sortConfig: SortConfig }) {
  if (sortConfig.key !== column) return <ArrowUpDown className="ml-1 h-3 w-3 opacity-45" />
  return sortConfig.direction === "asc" ? (
    <ArrowUp className="ml-1 h-3 w-3 text-foreground" />
  ) : (
    <ArrowDown className="ml-1 h-3 w-3 text-foreground" />
  )
}

function VideoThumb({ src, alt }: { src?: string | null; alt: string }) {
  const [failed, setFailed] = useState(false)
  if (!src || failed) {
    return (
      <div className="flex h-full w-full items-center justify-center bg-black text-muted-foreground/50">
        <VideoIcon className="h-3.5 w-3.5" />
      </div>
    )
  }
  return (
    <img
      src={src}
      alt={alt}
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="h-full w-full object-cover"
    />
  )
}

export function VideoDataTable({
  data,
  isLoading,
  selectedVideo,
  onSelectVideo,
}: VideoDataTableProps) {
  const { toast } = useToast()
  const [sortConfig, setSortConfig] = useState<SortConfig>({ key: "publishDate", direction: "desc" })
  const [currentPage, setCurrentPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [searchQuery, setSearchQuery] = useState("")

  const [visibleColumns, setVisibleColumns] = useState<Record<string, boolean>>({
    video: true,
    account: true,
    platform: true,
    playCount: true,
    likeCount: true,
    commentCount: true,
    collectCount: true,
    shareCount: false,
    interactions: true,
    publishDate: true,
    action: true,
  })

  const processedData = useMemo(() => {
    let filtered = [...data]

    if (searchQuery.trim()) {
      const query = searchQuery.trim().toLowerCase()
      filtered = filtered.filter(
        (item) =>
          (item.title || "").toLowerCase().includes(query) ||
          (item.videoId || "").toLowerCase().includes(query) ||
          (item.accountName || "").toLowerCase().includes(query) ||
          getPlatformMeta(item.platform).label.toLowerCase().includes(query)
      )
    }

    filtered.sort((a, b) => {
      const dir = sortConfig.direction === "asc" ? 1 : -1
      if (sortConfig.key === "publishDate") {
        const at = parsePublishDate(a.publishDate)?.getTime() ?? 0
        const bt = parsePublishDate(b.publishDate)?.getTime() ?? 0
        return (at - bt) * dir
      }
      if (sortConfig.key === "interactions") {
        return (videoInteractions(a) - videoInteractions(b)) * dir
      }
      const key = sortConfig.key
      const aVal = a[key]
      const bVal = b[key]
      const aValid = hasNumericMetric(aVal)
      const bValid = hasNumericMetric(bVal)
      if (!aValid && !bValid) return 0
      if (!aValid) return 1
      if (!bValid) return -1
      return (aVal - bVal) * dir
    })

    return filtered
  }, [data, searchQuery, sortConfig])

  const totalPages = Math.max(1, Math.ceil(processedData.length / pageSize))
  const safePage = Math.min(currentPage, totalPages)
  const paginatedData = processedData.slice((safePage - 1) * pageSize, safePage * pageSize)

  const handleSort = (key: SortKey) => {
    setSortConfig((current) => ({
      key,
      direction: current.key === key && current.direction === "desc" ? "asc" : "desc",
    }))
    setCurrentPage(1)
  }

  const columnLabels: Record<string, string> = {
    video: "作品标题",
    account: "账号",
    platform: "平台",
    playCount: "播放量",
    likeCount: "点赞",
    commentCount: "评论",
    collectCount: "收藏",
    shareCount: "分享",
    interactions: "总互动",
    publishDate: "发布时间",
    action: "操作",
  }

  const activeColCount = Object.values(visibleColumns).filter(Boolean).length

  const copyText = async (label: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value)
      toast({ title: `已复制${label}` })
    } catch {
      toast({ variant: "destructive", title: "复制失败" })
    }
  }

  return (
    <div className="space-y-3">
      {/* Table toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="relative w-full max-w-sm">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="搜索标题、作品 ID、账号或平台..."
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value)
              setCurrentPage(1)
            }}
            className="h-8 border-border bg-black pl-8 text-xs text-foreground placeholder:text-muted-foreground/60"
          />
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center border border-border bg-black p-0.5 text-[11px]">
            {[10, 20, 50].map((size) => (
              <button
                key={size}
                type="button"
                onClick={() => {
                  setPageSize(size)
                  setCurrentPage(1)
                }}
                className={cn(
                  "px-2 py-0.5 font-terminal transition-colors",
                  pageSize === size ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground"
                )}
              >
                {size}条
              </button>
            ))}
          </div>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="outline"
                size="sm"
                className="h-8 border-border bg-black px-2.5 text-xs text-foreground/85 hover:border-border hover:bg-accent"
              >
                <SlidersHorizontal className="mr-1.5 h-3.5 w-3.5" />
                显示列
                <ChevronDown className="ml-1.5 h-3 w-3 opacity-50" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-40 border-border bg-black p-1 text-foreground">
              {Object.keys(visibleColumns).map((key) => (
                <DropdownMenuCheckboxItem
                  key={key}
                  checked={visibleColumns[key]}
                  onCheckedChange={(checked) =>
                    setVisibleColumns((prev) => ({ ...prev, [key]: Boolean(checked) }))
                  }
                  className="h-7 cursor-pointer whitespace-nowrap py-1 pl-7 pr-2 text-xs leading-none focus:bg-accent"
                >
                  {columnLabels[key]}
                </DropdownMenuCheckboxItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {/* Data Grid */}
      <div className="overflow-x-auto border border-border">
        <Table>
          <TableHeader className="bg-black">
            <TableRow className="h-9 border-border hover:bg-transparent">
              {visibleColumns.video && (
                <TableHead className="min-w-[190px] font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                  作品
                </TableHead>
              )}
              {visibleColumns.account && (
                <TableHead className="min-w-[96px] font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                  账号
                </TableHead>
              )}
              {visibleColumns.platform && (
                <TableHead className="w-20 font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                  平台
                </TableHead>
              )}
              {visibleColumns.playCount && (
                <TableHead
                  onClick={() => handleSort("playCount")}
                  className="w-24 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center justify-end">
                    播放量 <SortIcon column="playCount" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.likeCount && (
                <TableHead
                  onClick={() => handleSort("likeCount")}
                  className="w-20 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center justify-end">
                    点赞 <SortIcon column="likeCount" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.commentCount && (
                <TableHead
                  onClick={() => handleSort("commentCount")}
                  className="w-20 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center justify-end">
                    评论 <SortIcon column="commentCount" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.collectCount && (
                <TableHead
                  onClick={() => handleSort("collectCount")}
                  className="w-20 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center justify-end">
                    收藏 <SortIcon column="collectCount" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.shareCount && (
                <TableHead
                  onClick={() => handleSort("shareCount")}
                  className="w-20 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center justify-end">
                    分享 <SortIcon column="shareCount" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.interactions && (
                <TableHead
                  onClick={() => handleSort("interactions")}
                  className="w-24 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center justify-end">
                    总互动 <SortIcon column="interactions" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.publishDate && (
                <TableHead
                  onClick={() => handleSort("publishDate")}
                  className="w-36 cursor-pointer font-terminal text-[10px] uppercase tracking-wider text-muted-foreground hover:text-foreground"
                >
                  <div className="flex items-center">
                    发布时间 <SortIcon column="publishDate" sortConfig={sortConfig} />
                  </div>
                </TableHead>
              )}
              {visibleColumns.action && (
                <TableHead className="w-20 text-right font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                  操作
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {processedData.length === 0 ? (
              <TableRow className="border-border hover:bg-transparent">
                <TableCell colSpan={activeColCount} className="h-28 text-center text-xs text-muted-foreground">
                  {isLoading ? "正在读取数据明细..." : "当前筛选条件下暂无作品明细"}
                </TableCell>
              </TableRow>
            ) : (
              paginatedData.map((video) => {
                const meta = getPlatformMeta(video.platform)
                const cleanTitle = (video.title || "").replace(/\s+/g, " ").trim() || "（无标题）"
                const totalInter = videoInteractions(video)
                return (
                  <TableRow
                    key={`${video.id}-${video.videoId}`}
                    onClick={() => onSelectVideo(video)}
                    className="h-12 cursor-pointer border-border/70 transition-colors hover:bg-accent/40"
                  >
                    {visibleColumns.video && (
                      <TableCell className="py-1.5">
                        <div className="flex items-center gap-2.5">
                          <div className="relative h-8 w-14 shrink-0 overflow-hidden border border-border bg-black">
                            <VideoThumb src={video.thumbnail} alt={cleanTitle} />
                          </div>
                          <div className="min-w-0 max-w-[200px]">
                            <p className="truncate text-xs font-medium text-foreground/95" title={video.title}>
                              {cleanTitle}
                            </p>
                            <p className="mt-0.5 truncate font-terminal text-[10px] text-muted-foreground/75">
                              {video.videoId}
                            </p>
                          </div>
                        </div>
                      </TableCell>
                    )}

                    {visibleColumns.account && (
                      <TableCell className="py-1.5">
                        <span className="block max-w-[130px] truncate text-xs text-foreground/80" title={video.accountName || video.accountId || ""}>
                          {video.accountName || video.accountId || "—"}
                        </span>
                      </TableCell>
                    )}

                    {visibleColumns.platform && (
                      <TableCell className="py-1.5">
                        <Badge
                          variant="outline"
                          className="inline-flex items-center gap-1.5 border-border bg-black px-1.5 py-0.5 text-[10px] font-normal text-foreground/85"
                        >
                          <Image src={meta.icon} alt={meta.label} width={11} height={11} className="object-contain" />
                          {meta.label}
                        </Badge>
                      </TableCell>
                    )}

                    {visibleColumns.playCount && (
                      <TableCell className="text-right font-terminal text-xs tabular-nums">
                        {hasNumericMetric(video.playCount) ? (
                          <span className="font-medium text-foreground">{formatCompactNumber(video.playCount)}</span>
                        ) : (
                          <span className="text-[11px] text-muted-foreground/70">未取得</span>
                        )}
                      </TableCell>
                    )}

                    {visibleColumns.likeCount && (
                      <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                        {formatCompactNumber(video.likeCount)}
                      </TableCell>
                    )}

                    {visibleColumns.commentCount && (
                      <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                        {formatCompactNumber(video.commentCount)}
                      </TableCell>
                    )}

                    {visibleColumns.collectCount && (
                      <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                        {formatCompactNumber(video.collectCount)}
                      </TableCell>
                    )}

                    {visibleColumns.shareCount && (
                      <TableCell className="text-right font-terminal text-xs tabular-nums text-foreground/90">
                        {hasNumericMetric(video.shareCount) ? formatCompactNumber(video.shareCount) : "—"}
                      </TableCell>
                    )}

                    {visibleColumns.interactions && (
                      <TableCell className="text-right font-terminal text-xs font-medium tabular-nums text-foreground">
                        {formatCompactNumber(totalInter)}
                      </TableCell>
                    )}

                    {visibleColumns.publishDate && (
                      <TableCell className="font-terminal text-[11px] tabular-nums text-muted-foreground">
                        {formatDateTimeLabel(video.publishDate)}
                      </TableCell>
                    )}

                    {visibleColumns.action && (
                      <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                        <div className="inline-flex items-center justify-end gap-1">
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => onSelectVideo(video)}
                            title="查看数据详情"
                            className="h-7 w-7 p-0 text-muted-foreground hover:bg-accent hover:text-foreground"
                          >
                            <Eye className="h-3.5 w-3.5" />
                            <span className="sr-only">查看详情</span>
                          </Button>
                          {video.videoUrl && (
                            <a
                              href={video.videoUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              title="打开原作品"
                              className="inline-flex h-7 w-7 items-center justify-center text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                            >
                              <ExternalLink className="h-3.5 w-3.5" />
                            </a>
                          )}
                        </div>
                      </TableCell>
                    )}
                  </TableRow>
                )
              })
            )}
          </TableBody>
        </Table>
      </div>

      {/* Pagination */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs text-muted-foreground">
        <span className="font-terminal tabular-nums">
          共 {processedData.length.toLocaleString()} 条记录 · 第 {processedData.length === 0 ? 0 : (safePage - 1) * pageSize + 1}–
          {Math.min(safePage * pageSize, processedData.length)} 条
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
            disabled={safePage <= 1 || processedData.length === 0}
            className="h-7 border-border bg-black px-2.5 text-xs text-foreground/80 hover:border-border hover:bg-accent"
          >
            上一页
          </Button>
          <span className="min-w-[56px] text-center font-terminal text-xs tabular-nums text-foreground/80">
            {processedData.length === 0 ? "0 / 0" : `${safePage} / ${totalPages}`}
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
            disabled={safePage >= totalPages || processedData.length === 0}
            className="h-7 border-border bg-black px-2.5 text-xs text-foreground/80 hover:border-border hover:bg-accent"
          >
            下一页
          </Button>
        </div>
      </div>

      {/* Video Detail Sheet */}
      <Sheet open={Boolean(selectedVideo)} onOpenChange={(open) => !open && onSelectVideo(null)}>
        <SheetContent
          side="right"
          className="w-[95vw] overflow-y-auto border-border bg-black text-foreground sm:w-[520px] sm:max-w-none"
        >
          {selectedVideo && (() => {
            const meta = getPlatformMeta(selectedVideo.platform)
            const totalInter = videoInteractions(selectedVideo)
            const er = videoEngagementRate(selectedVideo)
            return (
              <div className="space-y-5">
                <SheetHeader className="border-b border-border pb-4 text-left">
                  <div className="flex items-center gap-2">
                    <Badge
                      variant="outline"
                      className="inline-flex items-center gap-1.5 border-border bg-card px-2 py-0.5 text-[11px] text-foreground"
                    >
                      <Image src={meta.icon} alt={meta.label} width={12} height={12} className="object-contain" />
                      {meta.label}
                    </Badge>
                    {selectedVideo.accountName && (
                      <span className="truncate text-xs text-muted-foreground">{selectedVideo.accountName}</span>
                    )}
                  </div>
                  <SheetTitle className="pt-1 text-base font-semibold leading-snug text-foreground">
                    {(selectedVideo.title || "").split("\n")[0] || selectedVideo.videoId}
                  </SheetTitle>
                  <SheetDescription className="font-terminal text-[11px] text-muted-foreground">
                    发布于 {formatDateTimeLabel(selectedVideo.publishDate)}
                    {selectedVideo.lastUpdated ? ` · 最近同步 ${selectedVideo.lastUpdated}` : ""}
                  </SheetDescription>
                </SheetHeader>

                {/* Preview cover */}
                <div className="relative aspect-video w-full overflow-hidden border border-border bg-card">
                  <VideoThumb src={selectedVideo.thumbnail} alt={selectedVideo.title} />
                </div>

                {/* Metric bento */}
                <div className="grid grid-cols-3 gap-px border border-border bg-border">
                  {[
                    {
                      label: "播放量",
                      value: hasNumericMetric(selectedVideo.playCount)
                        ? formatExactNumber(selectedVideo.playCount)
                        : "未取得",
                    },
                    { label: "点赞", value: formatExactNumber(selectedVideo.likeCount) },
                    { label: "评论", value: formatExactNumber(selectedVideo.commentCount) },
                    { label: "收藏", value: formatExactNumber(selectedVideo.collectCount) },
                    {
                      label: "分享",
                      value: hasNumericMetric(selectedVideo.shareCount)
                        ? formatExactNumber(selectedVideo.shareCount)
                        : "—",
                    },
                    {
                      label: "综合互动率",
                      value: er !== null ? `${er.toFixed(2)}%` : `${formatCompactNumber(totalInter)} 互动`,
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

                {/* Full caption */}
                <div className="space-y-1.5 border border-border bg-card p-3">
                  <div className="flex items-center justify-between">
                    <span className="font-terminal text-[10px] uppercase tracking-wider text-muted-foreground">
                      完整文案
                    </span>
                    <button
                      type="button"
                      onClick={() => void copyText("文案", selectedVideo.title || "")}
                      className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                    >
                      <Copy className="h-3 w-3" />
                      复制
                    </button>
                  </div>
                  <p className="whitespace-pre-wrap break-words text-xs leading-relaxed text-foreground/90">
                    {selectedVideo.title || "（无文案）"}
                  </p>
                </div>

                {/* Technical metadata */}
                <div className="space-y-1.5 border border-border bg-card p-3 font-terminal text-[11px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-muted-foreground">作品 ID</span>
                    <button
                      type="button"
                      onClick={() => void copyText("作品 ID", selectedVideo.videoId)}
                      className="inline-flex items-center gap-1 text-foreground hover:underline"
                    >
                      {selectedVideo.videoId}
                      <Copy className="h-3 w-3 text-muted-foreground" />
                    </button>
                  </div>
                  {selectedVideo.accountId && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-muted-foreground">所属账号 ID</span>
                      <span className="truncate text-foreground/80">{selectedVideo.accountId}</span>
                    </div>
                  )}
                </div>

                {/* Actions */}
                <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
                  {selectedVideo.videoUrl && (
                    <Button asChild size="sm" className="h-8 bg-primary text-xs text-primary-foreground">
                      <a href={selectedVideo.videoUrl} target="_blank" rel="noopener noreferrer">
                        打开原作品
                        <ExternalLink className="ml-1.5 h-3.5 w-3.5" />
                      </a>
                    </Button>
                  )}
                  <Button
                    asChild
                    variant="outline"
                    size="sm"
                    className="h-8 border-border bg-black text-xs text-foreground hover:border-border hover:bg-accent"
                  >
                    <Link href={`/analytics/videos/${encodeURIComponent(selectedVideo.platform)}`}>
                      前往{meta.label}数据管理
                    </Link>
                  </Button>
                </div>
              </div>
            )
          })()}
        </SheetContent>
      </Sheet>
    </div>
  )
}
