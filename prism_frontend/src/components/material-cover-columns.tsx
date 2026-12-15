"use client"

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react"
import Image from "next/image"
import {
  Check,
  Crop,
  ImageIcon,
  Link2,
  Loader2,
  Star,
  Trash2,
  UploadCloud,
} from "lucide-react"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { ScrollArea } from "@/components/ui/scroll-area"
import { useToast } from "@/components/ui/use-toast"
import { backendBaseUrl } from "@/lib/env"
import {
  coverOrientationText,
  detectCoverRatio,
  detectMaterialRatio,
  type CoverRatioInfo,
} from "@/lib/cover-ratio"
import { type Material } from "@/lib/mock-data"
import { cn } from "@/lib/utils"

export interface MaterialCoverItem {
  id: string
  path: string
  platform: string
  orientation: string
  width: number
  height: number
  source?: string
}

/** 拖拽封面素材到视频封面格时写入的 dataTransfer 类型（由素材列表行写入）。 */
export const COVER_MATERIAL_MIME = "application/x-prism-cover-material"

/**
 * 可绑定的候选素材（封面素材 / 图片素材），由素材管理页用全量 materials 算好传进来，
 * 弹层里不再自己拉一遍列表，避免两个数据源不一致。
 */
export interface CoverCandidate {
  /** 素材 id（attach-material 里要转成数字） */
  id: string
  filename: string
  filesize?: number
  width?: number
  height?: number
  /** 已处理成可直接加载的缩略图地址 */
  src: string
  /** cover = 封面素材分栏；image = 普通图片素材分栏 */
  kind: "cover" | "image"
}

const PLATFORM_LABELS: Record<string, string> = {
  all: "通用",
  douyin: "抖音",
  xiaohongshu: "小红书",
  kuaishou: "快手",
  bilibili: "B站",
  wechat: "视频号",
  tiktok: "TikTok",
  youtube: "YouTube",
  instagram: "Instagram",
}

const platformLabel = (platform: string) => PLATFORM_LABELS[platform] || platform || "通用"

export function coverFileUrl(path?: string): string {
  if (!path) return ""
  if (/^https?:\/\//i.test(path)) return path
  return `${backendBaseUrl}/getFile?filename=${encodeURIComponent(path)}`
}

/** 读取封面真实像素长宽，自动识别比例（无需后端元数据）。 */
function useCoverRatio(src: string): { ratio: CoverRatioInfo | null; failed: boolean } {
  const [state, setState] = useState<{ src: string; ratio: CoverRatioInfo | null; failed: boolean }>({ src: "", ratio: null, failed: false })
  useEffect(() => {
    if (!src) return
    let active = true
    const image = new window.Image()
    image.onload = () => {
      if (active) setState({ src, ratio: detectCoverRatio(image.naturalWidth, image.naturalHeight), failed: false })
    }
    image.onerror = () => {
      if (active) setState({ src, ratio: null, failed: true })
    }
    image.src = src
    return () => {
      active = false
      image.onload = null
      image.onerror = null
    }
  }, [src])
  if (!src || state.src !== src) return { ratio: null, failed: false }
  return { ratio: state.ratio, failed: state.failed }
}

interface MaterialCoverProps {
  material: Material
  /** 主封面（cover_image）变更后回写列表状态 */
  onCoverChange?: (materialId: string, coverPath: string) => void
  /** 打开该素材的封面工坊（编辑详情） */
  onEdit?: (material: Material) => void
  /** 可绑定到本素材的候选图（封面素材 + 图片素材），由素材管理页传入 */
  coverCandidates?: CoverCandidate[]
}

/**
 * 「封面附属」二级分栏 · 封面单元格。
 * 下拉框内绑定/多选/删除/编辑该视频素材的封面，比例由图片像素自动识别。
 * 支持把「封面素材 / 图片素材」分栏的图片直接拖到格子上绑定，也能在弹层里勾选绑定。
 */
export function MaterialCoverCell({ material, onCoverChange, onEdit, coverCandidates }: MaterialCoverProps) {
  const { toast } = useToast()
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<MaterialCoverItem[]>([])
  const [loaded, setLoaded] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState<string | null>(null)
  const [pendingDelete, setPendingDelete] = useState<string[] | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  // 「从素材绑定」：展开候选列表 / 勾选的候选 / 逐张绑定进度 / 拖拽高亮
  const [showCandidates, setShowCandidates] = useState(false)
  const [candidateSelected, setCandidateSelected] = useState<Set<string>>(new Set())
  const [bindProgress, setBindProgress] = useState<{ done: number; total: number } | null>(null)
  const [dragActive, setDragActive] = useState(false)

  const mainCoverSrc = useMemo(() => coverFileUrl(material.cover_image), [material.cover_image])

  /** 候选按分栏分组；自己不能绑自己 */
  const candidateGroups = useMemo(() => {
    const usable = (coverCandidates || []).filter((item) => item.id !== material.id)
    return [
      { key: "cover" as const, title: "封面素材", items: usable.filter((item) => item.kind === "cover") },
      { key: "image" as const, title: "图片素材", items: usable.filter((item) => item.kind === "image") },
    ].filter((group) => group.items.length > 0)
  }, [coverCandidates, material.id])

  const candidateTotal = candidateGroups.reduce((sum, group) => sum + group.items.length, 0)

  const loadCovers = useCallback(async () => {
    if (!material.id) return
    setLoading(true)
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/files/${encodeURIComponent(material.id)}/covers`)
      const payload = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(payload?.detail || "封面列表读取失败")
      setItems(Array.isArray(payload?.data?.items) ? payload.data.items : [])
      setLoaded(true)
    } catch (error) {
      toast({ variant: "destructive", title: "封面读取失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setLoading(false)
    }
  }, [material.id, toast])

  useEffect(() => {
    if (!open || loaded) return
    void loadCovers()
  }, [open, loaded, loadCovers])

  useEffect(() => {
    // 切换素材时重置可选状态，避免串行操作到别的素材
    setItems([])
    setLoaded(false)
    setSelectedIds(new Set())
    setCandidateSelected(new Set())
    setShowCandidates(false)
    setBindProgress(null)
    setDragActive(false)
  }, [material.id])

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const bindCover = async (item: MaterialCoverItem) => {
    if (busy) return
    setBusy(`bind:${item.id}`)
    try {
      const response = await fetch(`/api/files/${encodeURIComponent(material.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cover_image: item.path }),
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(payload?.detail || "绑定封面失败")
      onCoverChange?.(material.id, item.path)
      toast({ title: "已绑定封面", description: `${detectCoverRatio(item.width, item.height)?.label || "自定义比例"} · 保存后生效于发布` })
    } catch (error) {
      toast({ variant: "destructive", title: "绑定封面失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setBusy(null)
    }
  }

  const clearCover = async () => {
    if (busy) return
    setBusy("clear")
    try {
      const response = await fetch(`/api/files/${encodeURIComponent(material.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cover_image: "" }),
      })
      if (!response.ok) throw new Error("清除封面失败")
      onCoverChange?.(material.id, "")
      toast({ title: "已清除主封面", description: "封面库中的图片仍然保留" })
    } catch (error) {
      toast({ variant: "destructive", title: "清除失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setBusy(null)
    }
  }

  const uploadCovers = async (files: File[]) => {
    if (!files.length || busy) return
    setBusy("upload")
    try {
      const form = new FormData()
      form.append("platform", "all")
      files.forEach((file) => form.append("images", file))
      const response = await fetch(`${backendBaseUrl}/api/v1/files/${encodeURIComponent(material.id)}/covers`, { method: "POST", body: form })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(payload?.detail || "上传失败")
      setItems(Array.isArray(payload?.data?.items) ? payload.data.items : [])
      setLoaded(true)
      toast({ title: "已加入封面附属", description: `新增 ${files.length} 张，比例已自动识别；点缩略图可设为主封面` })
    } catch (error) {
      toast({ variant: "destructive", title: "封面上传失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setBusy(null)
    }
  }

  /** 把一张素材（封面素材 / 图片素材）挂成本素材的封面；返回是否成功。 */
  const attachMaterial = async (candidateId: string) => {
    const response = await fetch(
      `${backendBaseUrl}/api/v1/files/${encodeURIComponent(material.id)}/covers/attach-material`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cover_file_id: Number(candidateId) }),
      },
    )
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(payload?.detail || "绑定封面失败")
    const library = payload?.data
    if (Array.isArray(library?.items)) {
      setItems(library.items)
      setLoaded(true)
    }
    return typeof payload?.cover_image === "string" ? payload.cover_image : ""
  }

  /** 逐张绑定多张候选素材：全部成功后主封面 = 最后一张，失败照实汇总。 */
  const bindCandidates = async (candidates: CoverCandidate[]) => {
    if (!candidates.length || busy) return
    setBusy("attach")
    setBindProgress({ done: 0, total: candidates.length })
    let lastPath = ""
    let lastFilename = ""
    const failures: string[] = []
    try {
      for (let index = 0; index < candidates.length; index += 1) {
        const candidate = candidates[index]
        setBindProgress({ done: index + 1, total: candidates.length })
        try {
          const coverPath = await attachMaterial(candidate.id)
          lastPath = coverPath
          lastFilename = candidate.filename
        } catch (error) {
          failures.push(`${candidate.filename}：${error instanceof Error ? error.message : "请稍后重试"}`)
        }
      }
      if (!failures.length) {
        await loadCovers()
        if (lastPath) onCoverChange?.(material.id, lastPath)
        setCandidateSelected(new Set())
        setShowCandidates(false)
        toast({
          title: `已绑定 ${candidates.length} 张`,
          description: lastFilename ? `主封面：${lastFilename}` : "封面库已更新",
        })
      } else {
        const succeeded = candidates.length - failures.length
        if (lastPath) {
          await loadCovers()
          onCoverChange?.(material.id, lastPath)
        }
        toast({
          variant: "destructive",
          title: `成功 ${succeeded} / 失败 ${failures.length}`,
          description: failures[0],
        })
      }
    } finally {
      setBindProgress(null)
      setBusy(null)
    }
  }

  const toggleCandidate = (id: string) => {
    setCandidateSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  /** 拖入绑定：素材行把 id 写进 dataTransfer，视频行的封面格接住。 */
  const handleDragOver = (event: DragEvent<HTMLButtonElement>) => {
    if (material.type === "image" || busy) return
    const types = Array.from(event.dataTransfer.types || [])
    if (!types.includes(COVER_MATERIAL_MIME) && !types.includes("text/plain")) return
    // 必须 preventDefault，浏览器才允许 drop
    event.preventDefault()
    event.dataTransfer.dropEffect = "copy"
    if (!dragActive) setDragActive(true)
  }

  const handleDragLeave = (event: DragEvent<HTMLButtonElement>) => {
    // 指针只是移到格子内部子元素时不算离开，避免高亮闪烁
    const next = event.relatedTarget as Node | null
    if (next && event.currentTarget.contains(next)) return
    setDragActive(false)
  }

  const handleDrop = async (event: DragEvent<HTMLButtonElement>) => {
    if (material.type === "image" || busy) return
    event.preventDefault()
    setDragActive(false)
    const rawId = event.dataTransfer.getData(COVER_MATERIAL_MIME) || event.dataTransfer.getData("text/plain")
    const draggedId = (rawId || "").trim()
    // 只认素材 id，防止从别处拖来的任意文本打到接口
    if (!/^\d+$/.test(draggedId)) return
    if (draggedId === material.id) {
      toast({ variant: "destructive", title: "不能绑到自己", description: "请换一个图片素材" })
      return
    }
    const candidate =
      candidateGroups.flatMap((group) => group.items).find((item) => item.id === draggedId) ||
      (coverCandidates || []).find((item) => item.id === draggedId)
    setBusy("attach")
    setBindProgress({ done: 1, total: 1 })
    try {
      const coverPath = await attachMaterial(draggedId)
      await loadCovers()
      if (coverPath) onCoverChange?.(material.id, coverPath)
      toast({ title: "已绑定封面", description: candidate?.filename || `素材 ${draggedId}` })
    } catch (error) {
      toast({ variant: "destructive", title: "绑定封面失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setBindProgress(null)
      setBusy(null)
    }
  }

  const cropCovers = async (targets: MaterialCoverItem[]) => {
    if (!targets.length || busy) return
    setBusy("crop")
    try {
      let latest: MaterialCoverItem[] | null = null
      for (const item of targets) {
        const response = await fetch(`${backendBaseUrl}/api/v1/files/${encodeURIComponent(material.id)}/covers/adapt`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: item.path, platform: item.platform }),
        })
        const payload = await response.json().catch(() => ({}))
        if (!response.ok) throw new Error(payload?.detail || "裁切失败")
        if (Array.isArray(payload?.data?.items)) latest = payload.data.items
      }
      if (latest) setItems(latest)
      else await loadCovers()
      toast({ title: "已裁切横竖版", description: `为 ${targets.length} 张封面生成 3:4 与 4:3 版本` })
    } catch (error) {
      toast({ variant: "destructive", title: "裁切失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setBusy(null)
    }
  }

  const deleteCovers = async (ids: string[]) => {
    if (!ids.length || busy) return
    setBusy("delete")
    const removed = items.filter((item) => ids.includes(item.id))
    try {
      let latest: MaterialCoverItem[] | null = null
      for (const id of ids) {
        const response = await fetch(`${backendBaseUrl}/api/v1/files/${encodeURIComponent(material.id)}/covers/${encodeURIComponent(id)}`, { method: "DELETE" })
        const payload = await response.json().catch(() => ({}))
        if (!response.ok) throw new Error(payload?.detail || "删除失败")
        if (Array.isArray(payload?.data?.items)) latest = payload.data.items
      }
      if (latest) setItems(latest)
      else await loadCovers()
      setSelectedIds(new Set())
      if (removed.some((item) => item.path === material.cover_image)) onCoverChange?.(material.id, "")
      toast({ title: "封面已删除", description: `已删除 ${ids.length} 张，其他封面保留` })
    } catch (error) {
      toast({ variant: "destructive", title: "删除失败", description: error instanceof Error ? error.message : "请稍后重试" })
    } finally {
      setBusy(null)
    }
  }

  const selectedItems = items.filter((item) => selectedIds.has(item.id))
  const allSelected = items.length > 0 && selectedIds.size === items.length

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label={`管理素材 ${material.filename} 的封面附属，可把封面素材拖到这里绑定`}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={(event) => void handleDrop(event)}
            className={cn(
              "flex w-full items-center gap-2 rounded-lg px-1 py-1 text-left transition-colors hover:bg-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60",
              open && "bg-accent/30",
              // 拖拽高亮：用主题蓝，不用纯白边框
              dragActive && "ring-2 ring-blue-400/70 bg-blue-400/10",
            )}
          >
            <span
              className={cn(
                "relative flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-md border bg-black transition-colors",
                dragActive ? "border-blue-400/70" : "border-border/70",
              )}
            >
              {mainCoverSrc ? (
                // 封面用原始比例展示，便于肉眼核对横竖版
                <Image src={mainCoverSrc} alt="封面缩略图" width={40} height={40} className="h-full w-full object-contain" unoptimized />
              ) : dragActive ? (
                <Link2 className="h-4 w-4 text-blue-400/80" />
              ) : (
                <ImageIcon className="h-4 w-4 text-foreground/25" />
              )}
            </span>
            <span className="min-w-0">
              <span className="block truncate text-xs font-medium text-foreground/85">
                {dragActive ? "松手即可绑定" : material.cover_image ? "已绑定" : "未绑定"}
              </span>
              <span className="block truncate text-[10px] text-muted-foreground">
                {dragActive
                  ? "把这张图设为主封面"
                  : loaded && items.length
                    ? `${items.length} 张封面`
                    : material.cover_image
                      ? "管理"
                      : "添加"}
              </span>
            </span>
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" sideOffset={8} className="w-[520px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border-border/70 bg-card p-0 text-foreground shadow-2xl">
          <div className="flex items-start justify-between gap-3 border-b border-border/60 px-4 py-3">
            <div className="min-w-0">
              <div className="text-sm font-semibold">封面附属</div>
              <div className="truncate text-[11px] text-muted-foreground" title={material.filename}>{material.filename}</div>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                className="h-8 border border-border/60"
                disabled={!!busy || candidateTotal === 0}
                title={candidateTotal === 0 ? "素材库里还没有可绑定的封面/图片素材" : "从封面素材或图片素材里挑一张绑进来"}
                onClick={() => setShowCandidates((prev) => !prev)}
              >
                <Link2 className="h-3.5 w-3.5" />
                <span className="ml-1.5">从素材绑定{candidateTotal ? `（${candidateTotal}）` : ""}</span>
              </Button>
              <Button size="sm" variant="secondary" className="h-8" disabled={!!busy} onClick={() => fileInputRef.current?.click()}>
                {busy === "upload" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <UploadCloud className="h-3.5 w-3.5" />}
                <span className="ml-1.5">绑定封面</span>
              </Button>
              {onEdit ? (
                <Button size="sm" variant="ghost" className="h-8 px-2 text-xs text-muted-foreground" onClick={() => { setOpen(false); onEdit(material) }}>
                  封面工坊
                </Button>
              ) : null}
            </div>
          </div>

          {showCandidates ? (
            <div className="border-b border-border/60">
              <div className="flex items-center justify-between gap-2 px-4 pt-2.5">
                <span className="text-[11px] font-medium text-foreground/75">从已有素材绑定</span>
                <span className="text-[11px] text-muted-foreground">
                  {bindProgress ? `绑定中 ${bindProgress.done}/${bindProgress.total}` : `已选 ${candidateSelected.size} 张`}
                </span>
              </div>
              <ScrollArea className="h-[280px]">
                <div className="space-y-3 p-4 pt-2">
                  {candidateGroups.length === 0 ? (
                    <p className="text-[11px] text-muted-foreground">素材库里还没有可绑定的封面素材或图片素材。</p>
                  ) : (
                    candidateGroups.map((group) => (
                      <div key={group.key} className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] text-muted-foreground">
                            {group.title} · {group.items.length} 张
                          </span>
                          <button
                            type="button"
                            className="text-[11px] text-foreground/60 underline-offset-2 hover:text-foreground hover:underline disabled:opacity-50"
                            disabled={!!busy}
                            onClick={() =>
                              setCandidateSelected((prev) => {
                                const next = new Set(prev)
                                const allPicked = group.items.every((item) => next.has(item.id))
                                group.items.forEach((item) => {
                                  if (allPicked) next.delete(item.id)
                                  else next.add(item.id)
                                })
                                return next
                              })
                            }
                          >
                            {group.items.every((item) => candidateSelected.has(item.id)) ? "取消本组" : "全选本组"}
                          </button>
                        </div>
                        <div className="grid grid-cols-3 gap-2">
                          {group.items.map((item) => {
                            const ratio = detectCoverRatio(item.width, item.height)
                            const picked = candidateSelected.has(item.id)
                            return (
                              <button
                                key={item.id}
                                type="button"
                                disabled={!!busy}
                                onClick={() => toggleCandidate(item.id)}
                                title={item.filename}
                                className={cn(
                                  "overflow-hidden rounded-lg border bg-black/30 p-1.5 text-left transition-colors disabled:opacity-60",
                                  picked ? "border-blue-400/60 ring-1 ring-blue-400/40" : "border-border/60 hover:border-border",
                                )}
                              >
                                <span className="block overflow-hidden rounded-md border border-border/40 bg-zinc-950">
                                  {item.src ? (
                                    <Image src={item.src} alt={item.filename} width={160} height={96} className="h-16 w-full object-contain" unoptimized />
                                  ) : (
                                    <span className="flex h-16 w-full items-center justify-center">
                                      <ImageIcon className="h-4 w-4 text-foreground/25" />
                                    </span>
                                  )}
                                </span>
                                <span className="mt-1 flex items-center gap-1">
                                  {/* 候选卡片本身是 button，勾选状态用纯展示的方块，避免 button 套 button */}
                                  <span
                                    aria-hidden="true"
                                    className={cn(
                                      "flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-sm border",
                                      picked ? "border-blue-400/70 bg-blue-400/80 text-black" : "border-border/70",
                                    )}
                                  >
                                    {picked ? <Check className="h-2.5 w-2.5" /> : null}
                                  </span>
                                  <span className="truncate text-[10px] text-foreground/75">{item.filename}</span>
                                </span>
                                <span className="mt-0.5 block truncate text-[10px] text-muted-foreground">
                                  {item.width && item.height ? `${item.width}×${item.height}` : "尺寸未知"}
                                  {ratio ? ` · ${ratio.label}` : ""}
                                </span>
                              </button>
                            )
                          })}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </ScrollArea>
              <div className="flex items-center justify-between gap-2 border-t border-border/60 px-4 py-2">
                <span className="text-[11px] text-muted-foreground">勾选后一次绑进封面库，最后一张为主封面</span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 px-2 text-[11px] text-muted-foreground"
                    disabled={!!busy}
                    onClick={() => { setShowCandidates(false); setCandidateSelected(new Set()) }}
                  >
                    收起
                  </Button>
                  <Button
                    size="sm"
                    className="h-7 px-2 text-[11px]"
                    disabled={!!busy || candidateSelected.size === 0}
                    onClick={() =>
                      void bindCandidates(
                        candidateGroups.flatMap((group) => group.items).filter((item) => candidateSelected.has(item.id)),
                      )
                    }
                  >
                    {busy === "attach" ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Link2 className="mr-1 h-3 w-3" />}
                    绑定所选（{candidateSelected.size}）
                  </Button>
                </div>
              </div>
            </div>
          ) : null}

          <div className="flex items-center justify-between gap-2 px-4 pt-2.5">
            <label className="flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
              <Checkbox
                checked={allSelected}
                onCheckedChange={() => setSelectedIds(allSelected ? new Set() : new Set(items.map((item) => item.id)))}
                disabled={!items.length}
                aria-label="全选封面"
              />
              全选 · 共 {items.length} 张
            </label>
            {selectedIds.size > 0 ? (
              <span className="text-[11px] text-foreground/60">已选 {selectedIds.size} 张</span>
            ) : (
              <span className="text-[11px] text-muted-foreground">比例按图片像素自动识别</span>
            )}
          </div>

          <ScrollArea className="h-[330px]">
            <div className="grid grid-cols-2 gap-2.5 p-4 pt-3">
              {loading ? (
                <div className="col-span-2 flex h-24 items-center justify-center gap-2 text-xs text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" /> 读取封面…
                </div>
              ) : items.length ? (
                items.map((item) => {
                  const ratio = detectCoverRatio(item.width, item.height)
                  const isMain = material.cover_image === item.path
                  const isSelected = selectedIds.has(item.id)
                  return (
                    <div
                      key={item.id}
                      className={cn(
                        "rounded-lg border bg-black/30 p-2 transition-colors",
                        isMain ? "border-blue-400/60" : "border-border/60",
                        isSelected && "ring-1 ring-blue-400/50",
                      )}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <Checkbox
                          checked={isSelected}
                          onCheckedChange={() => toggleSelect(item.id)}
                          aria-label="选择这张封面"
                        />
                        <div className="flex min-w-0 items-center gap-1">
                          {isMain ? <Badge variant="secondary" className="rounded px-1 py-0 text-[10px]">主封面</Badge> : null}
                          <span className="truncate text-[10px] text-muted-foreground">{platformLabel(item.platform)}</span>
                        </div>
                      </div>
                      <button
                        type="button"
                        className="mt-1.5 block w-full overflow-hidden rounded-md border border-border/40 bg-zinc-950"
                        aria-label="将这张封面设为主封面"
                        onClick={() => void bindCover(item)}
                      >
                        <Image src={coverFileUrl(item.path)} alt="封面" width={200} height={96} className="h-24 w-full object-contain" unoptimized />
                      </button>
                      <div className="mt-1.5 flex items-center justify-between gap-1">
                        <div className="flex min-w-0 items-center gap-1">
                          <Badge variant="outline" className="shrink-0 rounded px-1 py-0 text-[10px]">{ratio?.label || "?"}</Badge>
                          <span className="truncate text-[10px] text-muted-foreground">{ratio ? coverOrientationText(ratio.orientation) : "未知"}</span>
                          <span className="shrink-0 text-[10px] text-muted-foreground/60">{item.width}×{item.height}</span>
                        </div>
                        <div className="flex shrink-0 items-center gap-0.5">
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-6 w-6 text-foreground/50 hover:text-foreground"
                            title="设为主封面"
                            aria-label="设为主封面"
                            disabled={!!busy || isMain}
                            onClick={() => void bindCover(item)}
                          >
                            {busy === `bind:${item.id}` ? <Loader2 className="h-3 w-3 animate-spin" /> : <Star className="h-3 w-3" />}
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-6 w-6 text-foreground/50 hover:text-foreground"
                            title="裁切为 3:4 / 4:3（编辑）"
                            aria-label="裁切为横竖版"
                            disabled={!!busy}
                            onClick={() => void cropCovers([item])}
                          >
                            <Crop className="h-3 w-3" />
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-6 w-6 text-foreground/50 hover:text-red-400"
                            title="删除这张封面"
                            aria-label="删除这张封面"
                            disabled={!!busy}
                            onClick={() => setPendingDelete([item.id])}
                          >
                            <Trash2 className="h-3 w-3" />
                          </Button>
                        </div>
                      </div>
                    </div>
                  )
                })
              ) : (
                <div className={cn("col-span-2 rounded-lg border border-dashed p-6 text-center", dragActive ? "border-blue-400/60 bg-blue-400/5" : "border-border/70")}>
                  <ImageIcon className="mx-auto h-6 w-6 text-foreground/25" />
                  <p className="mt-2 text-xs text-muted-foreground">还没有封面附属</p>
                  <p className="text-[11px] text-muted-foreground/70">点右上角「从素材绑定」挑已有图片，或「绑定封面」从本地上传，也可以直接把左侧素材行拖到这个格子上</p>
                </div>
              )}
            </div>
          </ScrollArea>

          <div className="flex items-center justify-between gap-2 border-t border-border/60 px-4 py-2.5">
            <span className="text-[11px] text-muted-foreground">
              {material.cover_image ? "点缩略图可设为主封面 · 也可从左侧素材行拖进来" : "绑定后可设为主封面 · 也可从左侧素材行拖进来"}
            </span>
            <div className="flex items-center gap-1.5">
              {selectedIds.size > 0 ? (
                <>
                  <Button size="sm" variant="secondary" className="h-7 px-2 text-[11px]" disabled={!!busy} onClick={() => void cropCovers(selectedItems)}>
                    {busy === "crop" ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Crop className="mr-1 h-3 w-3" />}
                    批量裁切
                  </Button>
                  <Button size="sm" variant="destructive" className="h-7 px-2 text-[11px]" disabled={!!busy} onClick={() => setPendingDelete(selectedItems.map((item) => item.id))}>
                    <Trash2 className="mr-1 h-3 w-3" />
                    删除所选
                  </Button>
                </>
              ) : material.cover_image ? (
                <Button size="sm" variant="ghost" className="h-7 px-2 text-[11px] text-muted-foreground" disabled={!!busy} onClick={() => void clearCover()}>
                  {busy === "clear" ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : null}
                  清除主封面
                </Button>
              ) : null}
            </div>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            multiple
            className="hidden"
            onChange={(event) => {
              const files = Array.from(event.target.files || [])
              event.target.value = ""
              if (files.length) void uploadCovers(files)
            }}
          />
        </PopoverContent>
      </Popover>

      <AlertDialog open={!!pendingDelete} onOpenChange={(next) => { if (!next && busy !== "delete") setPendingDelete(null) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除{(pendingDelete?.length || 0) > 1 ? ` ${pendingDelete?.length} 张` : "这张"}封面？</AlertDialogTitle>
            <AlertDialogDescription>删除后无法恢复，其他封面会保留；若删除的是主封面，素材将回到未绑定状态。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy === "delete"}>取消</AlertDialogCancel>
            <AlertDialogAction
              disabled={busy === "delete"}
              className="bg-red-600 text-white hover:bg-red-700"
              onClick={(event) => {
                event.preventDefault()
                const ids = pendingDelete
                if (!ids?.length) return
                void deleteCovers(ids).then(() => setPendingDelete(null))
              }}
            >
              {busy === "delete" ? "删除中…" : "确认删除"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

/** 「封面附属」二级分栏 · 比例单元格：自动识别主封面比例，未绑定时给出建议比例。 */
export function MaterialCoverRatioCell({ material }: { material: Material }) {
  const src = useMemo(() => coverFileUrl(material.cover_image), [material.cover_image])
  const { ratio, failed } = useCoverRatio(src)
  const suggested = useMemo(() => detectMaterialRatio(material), [material])

  if (material.type === "image") {
    return <span className="text-xs text-foreground/30">—</span>
  }

  if (!material.cover_image) {
    return (
      <span className="text-[11px] text-foreground/40" title="尚未绑定封面">
        {suggested ? `建议 ${suggested.label}` : "未绑定"}
      </span>
    )
  }

  if (!ratio) {
    return (
      <span className="text-[11px] text-foreground/40" title={failed ? "封面文件读取失败" : "正在读取封面像素"}>
        {failed ? "未识别" : "识别中…"}
      </span>
    )
  }

  return (
    <div className="flex items-center gap-1.5">
      <Badge variant="outline" className="rounded-md border-border/70 px-1.5 py-0 text-[10px] font-normal">{ratio.label}</Badge>
      <span className="text-[10px] text-muted-foreground">{coverOrientationText(ratio.orientation)}</span>
    </div>
  )
}