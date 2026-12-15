"use client"

import { useState, type DragEvent } from "react"
import { ChevronDown, ChevronUp, Film, Link2, Loader2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import { MaterialThumbnail } from "@/components/material-thumbnail"
import { cn } from "@/lib/utils"
// 复用素材行写入的 dataTransfer 类型：只有本页的封面素材行会写这个 MIME
import { COVER_MATERIAL_MIME } from "@/components/material-cover-columns"
import { type Material } from "@/lib/mock-data"

/** 投放区默认露出多少个视频，超出的收进「展开全部」 */
const COLLAPSED_LIMIT = 8

interface CoverDropZoneProps {
  /** 可投放的视频（按最近上传排序） */
  videos: Material[]
  /** 已点选的封面素材；没有选中时投放区只接拖拽 */
  selectedSource: Material | null
  /** 是否有绑定请求在跑（禁用重复点击/拖拽） */
  busy: boolean
  /** 封面素材 → 视频：sourceId 是封面素材 id，videoId 是视频 id */
  onBind: (sourceId: string, videoId: string) => void
  /** 取消当前点选的封面素材 */
  onClearSelection: () => void
  className?: string
}

/**
 * 封面素材分栏的「拖到这里的视频」投放区。
 * 两条路径都能用：
 * 1. 拖拽：从下方列表把封面素材行拖到某个视频行上；
 * 2. 点选：先在列表里点选一张封面，再点视频行。
 * 只在 view==="cover" 渲染，视频分栏/全部分栏仍走行内封面格拖拽。
 */
export function CoverDropZone({
  videos,
  selectedSource,
  busy,
  onBind,
  onClearSelection,
  className,
}: CoverDropZoneProps) {
  const [expanded, setExpanded] = useState(false)
  const [dragActive, setDragActive] = useState(false)
  const [hoverVideoId, setHoverVideoId] = useState<string | null>(null)

  const hasMore = videos.length > COLLAPSED_LIMIT
  // 视频变少时「展开」自动失效，不用 effect 里 setState（会触发级联渲染）
  const visibleVideos = expanded && hasMore ? videos : videos.slice(0, COLLAPSED_LIMIT)

  const acceptsDrag = (event: DragEvent<HTMLElement>) => {
    const types = Array.from(event.dataTransfer.types || [])
    return types.includes(COVER_MATERIAL_MIME) || types.includes("text/plain")
  }

  const handleDragOver = (event: DragEvent<HTMLElement>) => {
    if (!acceptsDrag(event)) return
    // 必须 preventDefault，浏览器才允许 drop
    event.preventDefault()
    event.dataTransfer.dropEffect = "copy"
    if (!dragActive) setDragActive(true)
  }

  const handleDragLeave = (event: DragEvent<HTMLElement>) => {
    // 指针移到投放区内部子元素时不算离开
    const next = event.relatedTarget as Node | null
    if (next && event.currentTarget.contains(next)) return
    setDragActive(false)
    setHoverVideoId(null)
  }

  const handleDrop = (event: DragEvent<HTMLElement>) => {
    event.preventDefault()
    setDragActive(false)
    setHoverVideoId(null)
    // 只认素材 id，防止从别处拖来的任意文本打到接口
    const rawId = event.dataTransfer.getData(COVER_MATERIAL_MIME) || event.dataTransfer.getData("text/plain") || ""
    const sourceId = rawId.trim()
    if (!/^\d+$/.test(sourceId)) return
    // 拖到投放区空白处时松手：落到当前高亮的视频，否则落到第一个视频
    const target = hoverVideoId || videos[0]?.id
    if (!target || target === sourceId) return
    onBind(sourceId, target)
  }

  const handleVideoDragOver = (event: DragEvent<HTMLElement>, video: Material) => {
    if (!acceptsDrag(event)) return
    event.preventDefault()
    event.stopPropagation()
    event.dataTransfer.dropEffect = "copy"
    if (!dragActive) setDragActive(true)
    if (hoverVideoId !== video.id) setHoverVideoId(video.id)
  }

  const handleVideoDrop = (event: DragEvent<HTMLElement>, video: Material) => {
    if (!acceptsDrag(event)) return
    event.preventDefault()
    event.stopPropagation()
    setDragActive(false)
    setHoverVideoId(null)
    const rawId = event.dataTransfer.getData(COVER_MATERIAL_MIME) || event.dataTransfer.getData("text/plain") || ""
    const sourceId = rawId.trim()
    if (!/^\d+$/.test(sourceId)) return
    if (sourceId === video.id) return
    onBind(sourceId, video.id)
  }

  return (
    <section
      aria-label="把封面拖到视频上绑定"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className={cn(
        "mb-3 rounded-xl border border-dashed bg-card/60 p-3 transition-colors",
        // 拖拽高亮：主题蓝 ring + 17% 主题描边，不用纯白边框
        dragActive ? "border-blue-400/70 ring-2 ring-blue-400/60 bg-blue-400/5" : "border-border",
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border text-foreground/60">
          {dragActive ? <Link2 className="h-3.5 w-3.5 text-blue-400/80" /> : <Film className="h-3.5 w-3.5" />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-xs font-medium text-foreground/85">
            {dragActive ? "松手即可绑定到视频" : "拖到这里的视频"}
          </p>
          <p className="truncate text-[11px] text-muted-foreground">
            {selectedSource
              ? `已选封面：${selectedSource.filename} —— 点下面任一视频即可绑定`
              : "把下方封面素材行拖到视频行，或先点选一张封面再点视频"}
          </p>
        </div>
        {selectedSource && (
          <Button
            variant="ghost"
            size="sm"
            className="h-7 shrink-0 px-2 text-[11px] text-foreground/60 hover:text-foreground"
            onClick={onClearSelection}
          >
            取消选择
          </Button>
        )}
        {selectedSource && (
          <span
            className="flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-md border border-border/70"
            title={selectedSource.filename}
          >
            <MaterialThumbnail material={selectedSource} size={36} />
          </span>
        )}
      </div>

      {videos.length === 0 ? (
        <p className="mt-2 rounded-lg border border-border/60 px-3 py-2 text-[11px] text-muted-foreground">
          还没有视频素材，先上传视频才能绑定封面。
        </p>
      ) : (
        <>
          <ul className="mt-2 max-h-[196px] space-y-1 overflow-y-auto pr-1">
            {visibleVideos.map((video) => {
              const highlighted = hoverVideoId === video.id
              const clickable = !!selectedSource && !busy
              return (
                <li key={video.id}>
                  <button
                    type="button"
                    disabled={busy}
                    onDragOver={(event) => handleVideoDragOver(event, video)}
                    onDrop={(event) => handleVideoDrop(event, video)}
                    onClick={() => {
                      if (!selectedSource || busy) return
                      if (video.id === selectedSource.id) return
                      onBind(selectedSource.id, video.id)
                    }}
                    title={
                      selectedSource
                        ? `把「${selectedSource.filename}」设为 ${video.filename} 的封面`
                        : "把封面素材拖到这一行即可绑定"
                    }
                    className={cn(
                      "flex w-full items-center gap-2 rounded-lg border px-2 py-1.5 text-left text-xs transition-colors",
                      "border-border/60 hover:border-border hover:bg-accent/40",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60",
                      clickable && "cursor-pointer",
                      highlighted && "border-blue-400/70 bg-blue-400/10 ring-2 ring-blue-400/60",
                      busy && "opacity-60",
                    )}
                  >
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded border border-border/70 bg-zinc-950">
                      <MaterialThumbnail material={video} size={30} />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{video.filename}</span>
                      <span className="block truncate text-[10px] text-muted-foreground">
                        {video.cover_image ? "已有封面 · 覆盖绑定" : "未绑定封面"}
                      </span>
                    </span>
                    <span className="flex shrink-0 items-center gap-1 text-[11px] text-muted-foreground">
                      {busy ? (
                        <>
                          <Loader2 className="h-3 w-3 animate-spin" />
                          绑定中…
                        </>
                      ) : highlighted ? (
                        "松手绑定"
                      ) : selectedSource ? (
                        "设为封面"
                      ) : (
                        "拖到这里"
                      )}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
          {hasMore && (
            <Button
              variant="ghost"
              size="sm"
              className="mt-1 h-7 w-full justify-center gap-1 text-[11px] text-foreground/60 hover:text-foreground"
              onClick={() => setExpanded((prev) => !prev)}
              aria-expanded={expanded}
            >
              {expanded ? (
                <>
                  <ChevronUp className="h-3.5 w-3.5" />
                  收起
                </>
              ) : (
                <>
                  <ChevronDown className="h-3.5 w-3.5" />
                  展开全部 {videos.length} 个视频
                </>
              )}
            </Button>
          )}
        </>
      )}
    </section>
  )
}
