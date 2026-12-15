"use client"

import { Suspense, startTransition, useEffect, useMemo, useState, type DragEvent } from "react"
import { useQuery } from "@tanstack/react-query"
import {
  Trash2,
  UploadCloud,
  FileText,
  Plus,
  X,
  RefreshCw,
  Sparkles,
  Wand2,
  Link2,
  GripVertical,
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
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader } from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { useToast } from "@/components/ui/use-toast"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { ScrollArea } from "@/components/ui/scroll-area"
import { DataTable } from "@/components/ui/data-table"
import { fetcher } from "@/lib/api"
import { useSearchParams } from "next/navigation"
import { backendBaseUrl } from "@/lib/env"
import { FileUpload } from "@/components/ui/file-upload"
import { type Material } from "@/lib/mock-data"
import { frontendMaterialsResponseSchema } from "@/lib/schemas"
import { type ColumnDef } from "@tanstack/react-table"
import { cn } from "@/lib/utils"
import { MaterialPresetMenu } from "@/components/material-preset-menu"
import { MaterialEditorSheet } from "@/components/material-editor-sheet"
import { MaterialCoverCell, MaterialCoverRatioCell, COVER_MATERIAL_MIME, type CoverCandidate } from "@/components/material-cover-columns"
import { CoverDropZone } from "@/components/cover-drop-zone"
import { MaterialThumbnail } from "@/components/material-thumbnail"
import { toFileUrl } from "@/lib/file-url"
import { ensureVideoFirstFrame } from "@/lib/video-thumbnail"
import { PageHeader } from "@/components/layout/page-scaffold"

type MaterialView = "all" | "image" | "video" | "cover"

/** 限制文件名显示长度，但始终保留扩展名(如 .mp4/.jpg)，便于区分视频/图片 */
function truncateFilename(name: string, maxLen = 24): string {
  if (!name) return ""
  const dot = name.lastIndexOf(".")
  const ext = dot > 0 ? name.slice(dot) : ""
  const base = dot > 0 ? name.slice(0, dot) : name
  if (name.length <= maxLen) return name
  const keepBase = Math.max(1, maxLen - 1 - ext.length)
  if (base.length <= keepBase) return name
  return `${base.slice(0, keepBase)}…${ext}`
}

/** 根据扩展名判断是否为图片，用于预览(图片)与视频区分 */
function isImageFile(name: string): boolean {
  return /\.(jpe?g|png|gif|webp|bmp|avif|heic|heif)$/i.test(name || "")
}

/** 能不能把这个素材拖到视频行的封面格上绑定（只有图片素材/封面素材可以）。 */
function isBindableCoverMaterial(material: Material): boolean {
  if (material.type !== "image") return false
  return material.kind === "cover" || material.kind === "image" || !material.kind
}

/** 拖拽写入 dataTransfer：自定义 MIME 给封面格识别，纯文本里放 id 兜底。 */
function writeCoverDragData(event: DragEvent<HTMLElement>, material: Material) {
  if (!isBindableCoverMaterial(material)) return
  event.dataTransfer.setData(COVER_MATERIAL_MIME, material.id)
  event.dataTransfer.setData("text/plain", material.id)
  event.dataTransfer.effectAllowed = "copy"
}

function MaterialsPageContent({ view }: { view: MaterialView }) {
  const searchParams = useSearchParams()
  const { toast } = useToast()

  // State - Must be declared BEFORE useQuery to avoid TDZ errors
  const [materials, setMaterials] = useState<Material[]>([])
  const [keyword, setKeyword] = useState("")
  const [statusFilter, setStatusFilter] = useState<"all" | Material["status"]>("all")
  const [groupFilter, setGroupFilter] = useState<string>("all")

  // Queries
  const { data: materialsResponse, refetch } = useQuery({
    queryKey: ["materials", keyword],
    queryFn: () => {
      const params = new URLSearchParams()
      if (keyword) params.append("keyword", keyword)
      const url = keyword ? `/api/materials?${params.toString()}` : "/api/materials"
      return fetcher(url, frontendMaterialsResponseSchema)
    },
  })

  // Upload State
  const [uploadDialogOpen, setUploadDialogOpen] = useState(false)
  const [filesToUpload, setFilesToUpload] = useState<File[]>([])
  const [uploadGroup, setUploadGroup] = useState<string>("none")
  const [showNewGroup, setShowNewGroup] = useState(false)
  const [newGroupName, setNewGroupName] = useState("")
  const [localGroupOptions, setLocalGroupOptions] = useState<string[]>([])
  const [showGroupManager, setShowGroupManager] = useState(false)
  const [groupActionBusy, setGroupActionBusy] = useState(false)
  const [editingGroup, setEditingGroup] = useState<string | null>(null)
  const [editingGroupName, setEditingGroupName] = useState("")
  const [uploading, setUploading] = useState(false)

  // Explicit Sync State (for the button)
  const [isSyncing, setIsSyncing] = useState(false)

  // Edit Sheet State
  const [selectedPreset, setSelectedPreset] = useState("default")
  const [selectedMaterial, setSelectedMaterial] = useState<Material | null>(null)
  const [editForm, setEditForm] = useState({
    title: "",
    description: "",
    tags: "",
    note: "",
    group: "",
    cover_image: ""
  })
  const [aiGenerating, setAiGenerating] = useState<string | null>(null) // 'title' | 'desc' | 'tags' | 'cover'
  const [coverPrompt, setCoverPrompt] = useState("")

  // Preview Dialog State
  const [previewMaterial, setPreviewMaterial] = useState<Material | null>(null)
  // 视频预览海报：优先主封面，其次自动提取的首帧
  const [videoFrames, setVideoFrames] = useState<Record<string, string>>({})
  useEffect(() => {
    if (!previewMaterial || previewMaterial.type !== "video") return
    const id = previewMaterial.id
    void ensureVideoFirstFrame(id).then((url) => {
      if (url) setVideoFrames((prev) => (prev[id] ? prev : { ...prev, [id]: url }))
    })
  }, [previewMaterial])

  // Multi-select State
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [isAllSelected, setIsAllSelected] = useState(false)
  // 批量变更分组的目标；空字符串表示「移出分组」
  const [bulkGroup, setBulkGroup] = useState<string>("")
  // 封面分栏：「挂到视频」当前要挂的封面素材
  const [attachSource, setAttachSource] = useState<Material | null>(null)
  const [attachBusy, setAttachBusy] = useState(false)

  const formatDuration = (seconds: unknown): string => {
    const n = typeof seconds === "number" ? seconds : Number(seconds)
    if (!Number.isFinite(n) || n <= 0) return "-"
    const total = Math.round(n)
    const m = Math.floor(total / 60)
    const s = total % 60
    return m > 0 ? `${m}:${String(s).padStart(2, "0")}` : `${s}s`
  }

  const formatResolution = (material: Material): string => {
    const w = (material as any).video_width
    const h = (material as any).video_height
    const ar = (material as any).aspect_ratio
    if (!w || !h) return "-"
    const ratio = ar ? ` (${ar})` : ""
    return `${w}×${h}${ratio}`
  }

  const getPreviewUrl = (material: Material | null) => {
    if (!material) return ""
    return toFileUrl((material as any).fileUrl || (material as any).storageKey || (material as any).file_path || "")
  }

  // Update local state when query data changes
  useEffect(() => {
    if (!materialsResponse?.data?.data) return
    startTransition(() => {
      setMaterials(materialsResponse.data.data)
    })
  }, [materialsResponse])

  // 当选中素材时，将其信息填充到编辑表单 (for legacy components if needed)
  useEffect(() => {
    if (selectedMaterial) {
      setEditForm({
        title: selectedMaterial.title || selectedMaterial.filename.split('.').slice(0, -1).join('.') || "",
        description: selectedMaterial.description || "",
        tags: selectedMaterial.tags || "",
        note: selectedMaterial.note || "",
        group: selectedMaterial.group || "none",
        cover_image: selectedMaterial.cover_image || ""
      })
      setCoverPrompt(`为视频 "${selectedMaterial.filename}" 生成一张吸引人的封面，风格现代，高清晰度`)
    }
  }, [selectedMaterial])

  // Filter Logic from searchParams
  useEffect(() => {
    const statusParam = searchParams.get("status") as any
    if (statusParam === "pending" || statusParam === "published" || statusParam === "all") {
      setStatusFilter(statusParam)
    }
    const groupParam = searchParams.get("group")
    if (groupParam) {
      setGroupFilter(groupParam)
    }
  }, [searchParams])

  const groupOptions = useMemo(() => {
    const set = new Set<string>()
    materials.forEach((m) => {
      if (m.group) set.add(m.group)
    })
    return Array.from(set).sort()
  }, [materials])

  const uploadGroupOptions = useMemo(() => {
    return Array.from(new Set([...groupOptions, ...localGroupOptions])).sort()
  }, [groupOptions, localGroupOptions])

  const filteredMaterials = useMemo(() => {
    return materials.filter((material) => {
      const matchStatus = statusFilter === "all" || material.status === statusFilter
      const matchGroup = groupFilter === "all" || (groupFilter === "none" ? !material.group : (material.group || "") === groupFilter)
      // 封面是图片的一种用途，必须先从图片视图里排掉，否则同一张图会在两个分栏里各出现一次。
      const matchType =
        view === "all"
          ? true
          : view === "cover"
            ? material.kind === "cover"
            : view === "image"
              ? material.type === "image" && material.kind !== "cover"
              : view === "video"
                // 视频分栏额外带上可拖拽的封面素材/图片素材：否则本分栏没有源行，
                // 封面格就永远没法用拖拽。它们不挂封面，封面列显示「—」。
                ? material.type === "video" || isBindableCoverMaterial(material)
                : material.type === view
      return matchStatus && matchGroup && matchType
    })
  }, [materials, statusFilter, groupFilter, view])

  // --- Actions ---

  const handleSync = async () => {
    setIsSyncing(true)
    const attempt = async (url: string) => {
      const res = await fetch(url, { method: "POST" })
      const text = await res.text()
      let data: any = {}
      try {
        data = JSON.parse(text)
      } catch {
        data = { message: text || "" }
      }
      return { ok: res.ok, status: res.status, data }
    }

    try {
      let result = await attempt(`/api/files/sync`)
      if (!result.ok) {
        result = await attempt(`${backendBaseUrl}/api/v1/files/sync`)
      }

      if (result.ok && result.data?.success !== false) {
        toast({
          variant: "success",
          title: "同步完成",
          description: `扫描 ${result.data?.data?.scanned ?? 0} 个文件，新增 ${result.data?.data?.added ?? 0} 个`
        })
        await refetch()
      } else {
        throw new Error(result.data?.message || `Sync failed (${result.status})`)
      }
    } catch (error: any) {
      console.error("sync failed", error)
      toast({
        variant: "destructive",
        title: "同步失败",
        description: error?.message || "无法连接到后端服务"
      })
    } finally {
      setIsSyncing(false)
    }
  }

  const handleDelete = async (id: string) => {
    try {
      console.log('[材料删除] 开始删除，ID:', id)
      const response = await fetch(`${backendBaseUrl}/api/v1/files/${encodeURIComponent(id)}`, {
        method: 'DELETE'
      })
      console.log('[材料删除] 响应状态:', response.status, response.statusText)

      if (!response.ok) {
        const errorText = await response.text()
        console.error('[材料删除] 删除失败:', errorText)
        throw new Error(`删除失败: ${response.status} ${errorText}`)
      }

      const result = await response.json()
      console.log('[材料删除] 删除成功:', result)

      toast({ title: "素材已删除", description: "该文件将无法再用于发布任务" })
      await refetch()
    } catch (error) {
      console.error('[材料删除] 异常:', error)
      toast({
        variant: "destructive",
        title: "删除失败",
        description: error instanceof Error ? error.message : "请稍后重试"
      })
    }
  }

  const handleToggleSelect = (id: string) => {
    const newSelected = new Set(selectedIds)
    if (newSelected.has(id)) {
      newSelected.delete(id)
    } else {
      newSelected.add(id)
    }
    setSelectedIds(newSelected)
    setIsAllSelected(newSelected.size === filteredMaterials.length && filteredMaterials.length > 0)
  }

  const handleToggleSelectAll = () => {
    if (isAllSelected) {
      setSelectedIds(new Set())
      setIsAllSelected(false)
    } else {
      const allIds = new Set(filteredMaterials.map(m => m.id))
      setSelectedIds(allIds)
      setIsAllSelected(true)
    }
  }

  const handleBatchDelete = async () => {
    if (selectedIds.size === 0) return

    const totalCount = selectedIds.size
    const ids = Array.from(selectedIds).map(id => parseInt(id))

    try {
      console.log(`[批量删除] 使用批量删除API删除 ${totalCount} 个素材`)

      // 🚀 使用新的批量删除API - 单次请求完成所有删除
      const response = await fetch(`${backendBaseUrl}/api/v1/files/batch-delete`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          file_ids: ids
        })
      })

      if (!response.ok) {
        const errorText = await response.text()
        throw new Error(`批量删除失败: ${response.status} ${errorText}`)
      }

      const result = await response.json()
      const { success_count, failed_count, failed_ids } = result.data

      console.log(`[批量删除] 完成: 成功=${success_count}, 失败=${failed_count}`, failed_ids)

      if (failed_count === 0) {
        toast({
          title: "批量删除成功",
          description: `已删除 ${success_count} 个素材`
        })
      } else {
        toast({
          variant: "destructive",
          title: "部分删除失败",
          description: `成功: ${success_count}, 失败: ${failed_count}（ID: ${failed_ids.join(', ')}）`
        })
      }

      setSelectedIds(new Set())
      setIsAllSelected(false)
      await refetch()
    } catch (error) {
      console.error('[批量删除] 异常:', error)
      toast({
        variant: "destructive",
        title: "批量删除失败",
        description: error instanceof Error ? error.message : "请稍后重试"
      })
    }
  }

  const handleBatchGroup = async () => {
    if (selectedIds.size === 0) return
    const ids = Array.from(selectedIds).map(id => parseInt(id))
    const target = bulkGroup.trim()
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/files/bulk-group`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids, group: target || null }),
      })
      if (!response.ok) {
        const errorText = await response.text()
        throw new Error(`变更分组失败: ${response.status} ${errorText}`)
      }
      const result = await response.json()
      const updated = result?.data?.updated ?? ids.length
      toast({
        title: "分组已更新",
        description: target
          ? `已将 ${updated} 个素材移到「${target}」`
          : `已将 ${updated} 个素材移出分组`,
      })
      setSelectedIds(new Set())
      setIsAllSelected(false)
      await refetch()
    } catch (error) {
      console.error('[批量分组] 异常:', error)
      toast({
        variant: "destructive",
        title: "变更分组失败",
        description: error instanceof Error ? error.message : "请稍后重试",
      })
    }
  }

  const videoOptions = useMemo(
    () => materials.filter(m => m.type === "video"),
    [materials]
  )

  // 可绑进视频封面的候选：封面素材 + 普通图片素材，直接从全量列表算，弹层不再单独拉接口
  const coverCandidates = useMemo<CoverCandidate[]>(
    () =>
      materials
        .filter(m => m.type === "image")
        .filter(m => m.kind === "cover" || m.kind === "image" || !m.kind)
        .map(m => ({
          id: m.id,
          filename: m.filename,
          filesize: m.filesize,
          width: m.video_width,
          height: m.video_height,
          // 候选只收图片素材：优先主封面，其次素材自身文件。
          // m.fileUrl 已经是完整 URL（/api/materials 里就是 getFile 链接），不能再进 toFileUrl 二次拼接。
          src: m.cover_image ? toFileUrl(m.cover_image) : m.storageKey ? toFileUrl(m.storageKey) : m.fileUrl || "",
          kind: m.kind === "cover" ? ("cover" as const) : ("image" as const),
        })),
    [materials]
  )

  /**
   * 把某个封面素材/图片素材挂成某个视频的主封面。
   * 弹层「挂到视频」和「拖到这里的视频」投放区共用这一条接口，别写第二份 fetch。
   * 返回 { sourceFilename, videoFilename } 供调用方拼 toast。
   */
  const attachCoverToVideo = async (sourceId: string, videoId: string) => {
    const source = materials.find(m => m.id === sourceId)
    const video = materials.find(m => m.id === videoId)
    const response = await fetch(
      `${backendBaseUrl}/api/v1/files/${encodeURIComponent(videoId)}/covers/attach-material`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cover_file_id: Number(sourceId) }),
      }
    )
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(payload?.detail || '挂封面失败')
    return {
      sourceFilename: source?.filename ?? sourceId,
      videoFilename: video?.filename ?? videoId,
    }
  }

  /** 投放区/弹层里选中的封面素材；null 表示没有选中，投放区只接拖拽 */
  const dropSource = useMemo<Material | null>(() => {
    if (attachSource) return attachSource
    if (selectedIds.size !== 1) return null
    const [onlyId] = Array.from(selectedIds)
    const material = materials.find(m => m.id === onlyId)
    return material && isBindableCoverMaterial(material) ? material : null
  }, [attachSource, selectedIds, materials])

  const handleAttachCover = async (videoId: string) => {
    if (!attachSource) return
    setAttachBusy(true)
    try {
      const { videoFilename } = await attachCoverToVideo(attachSource.id, videoId)
      toast({
        variant: 'success',
        title: '已挂到视频',
        description: `${videoFilename} 的主封面已更新`,
      })
      setAttachSource(null)
      await refetch()
    } catch (error) {
      toast({
        variant: 'destructive',
        title: '挂封面失败',
        description: error instanceof Error ? error.message : '请稍后重试',
      })
    } finally {
      setAttachBusy(false)
    }
  }

  /** 投放区绑定：拖拽进来或点选视频都走这里，成功后清掉选中态并刷新列表 */
  const handleDropBind = async (sourceId: string, videoId: string) => {
    if (attachBusy) return
    if (sourceId === videoId) return
    const source = materials.find(m => m.id === sourceId)
    if (source && !isBindableCoverMaterial(source)) {
      toast({
        variant: 'destructive',
        title: '这张素材不能当封面',
        description: '只有图片素材/封面素材可以绑定到视频',
      })
      return
    }
    setAttachBusy(true)
    try {
      const { sourceFilename, videoFilename } = await attachCoverToVideo(sourceId, videoId)
      toast({
        variant: 'success',
        title: '已绑定封面',
        description: `${sourceFilename} → ${videoFilename}`,
      })
      // 绑定完清掉点选态，避免下一条视频被误绑同一张封面
      setSelectedIds(new Set())
      setIsAllSelected(false)
      setAttachSource(null)
      await refetch()
    } catch (error) {
      toast({
        variant: 'destructive',
        title: '绑定封面失败',
        description: error instanceof Error ? error.message : '请稍后重试',
      })
    } finally {
      setAttachBusy(false)
    }
  }

  /** 投放区里最近 8 个视频：按上传时间倒序，新素材排前面 */
  const dropZoneVideos = useMemo(
    () =>
      [...videoOptions].sort((a, b) =>
        String(b.uploadTime || b.uploadedAt || "").localeCompare(String(a.uploadTime || a.uploadedAt || ""))
      ),
    [videoOptions]
  )

  const handleUpload = async () => {
    if (!filesToUpload.length) return
    const group = (uploadGroup === "none" ? "" : uploadGroup).trim()
    setUploading(true)
    try {
      for (const file of filesToUpload) {
        const formData = new FormData()
        formData.append('file', file)
        if (group) formData.append('group', group)
        // 从哪个分栏上传就标什么用途，避免文件名没带「封面」的封面图落进图片素材
        if (view === "cover" || view === "image") formData.append('kind', view)
        await fetch(`/api/files/upload-save`, { method: 'POST', body: formData })
      }
      setFilesToUpload([])
      setUploadGroup("none")
      setShowNewGroup(false)
      setNewGroupName("")
      setUploadDialogOpen(false)
      toast({ variant: 'success', title: '上传成功' })
      await refetch()
    } catch (error) {
      toast({ variant: 'destructive', title: '上传失败' })
    } finally {
      setUploading(false)
    }
  }

  // 封面附属：主封面变更后同步列表/预览/编辑态的封面字段
  const handleCoverChange = (materialId: string, coverPath: string) => {
    setMaterials(prev => prev.map(item => item.id === materialId ? { ...item, cover_image: coverPath } : item))
    setPreviewMaterial(prev => prev && prev.id === materialId ? { ...prev, cover_image: coverPath } : prev)
    setSelectedMaterial(prev => prev && prev.id === materialId ? { ...prev, cover_image: coverPath } : prev)
  }

  // --- Columns ---
  const columns: ColumnDef<Material>[] = [
    {
      id: "select",
      size: 52,
      header: () => (
        <div className="flex items-center">
          <input
            type="checkbox"
            checked={isAllSelected}
            onChange={handleToggleSelectAll}
            className="h-4 w-4 rounded border-border/80 bg-black text-primary focus:ring-2 focus:ring-primary cursor-pointer"
          />
        </div>
      ),
      cell: ({ row }) => (
        <div className="flex items-center">
          <input
            type="checkbox"
            checked={selectedIds.has(row.original.id)}
            onChange={() => handleToggleSelect(row.original.id)}
            className="h-4 w-4 rounded border-border/80 bg-black text-primary focus:ring-2 focus:ring-primary cursor-pointer"
          />
        </div>
      ),
    },
    {
      accessorKey: "filename",
      header: "文件名",
      size: 196,
      cell: ({ row }) => {
        const hasTitle = !!row.original.title && row.original.title !== row.original.filename
        const primary = (hasTitle ? row.original.title : row.original.filename) ?? ""
        // 只看「这一行是不是图片素材」，跟当前在哪个分栏无关：
        // 封面素材 / 图片素材在任何分栏（全部、视频、封面、图片）里都可拖
        const draggable = isBindableCoverMaterial(row.original)
        // 封面分栏里，点文件名格 = 选中这张封面，再点投放区里的视频即可绑定
        const selectable = view === "cover" && draggable
        const selected = selectable && dropSource?.id === row.original.id
        return (
          <div
            className={cn("flex items-center gap-2 min-w-0", selectable && "cursor-pointer rounded-lg px-1 py-0.5 -mx-1 select-none")}
            // 整行可拖：拖到视频行的封面格即绑定为主封面
            draggable={draggable}
            onDragStart={draggable ? (event) => writeCoverDragData(event, row.original) : undefined}
            onClick={selectable ? () => setAttachSource(selected ? null : row.original) : undefined}
            title={
              draggable
                ? "可拖到视频行的「封面」格绑定" + (selectable ? "；或点一下选中，再点投放区里的视频" : "")
                : undefined
            }
            role={selectable ? "button" : undefined}
            tabIndex={selectable ? 0 : undefined}
            aria-pressed={selectable ? selected : undefined}
            onKeyDown={selectable ? (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setAttachSource(selected ? null : row.original) } } : undefined}
          >
            <span className={cn("shrink-0", draggable && "cursor-grab active:cursor-grabbing")}>
              <MaterialThumbnail material={row.original} size={40} onPreview={(material) => setPreviewMaterial(material)} />
            </span>
            <div className="flex min-w-0 flex-col gap-0.5">
              <div className="truncate font-medium" title={primary}>
                {hasTitle ? primary : truncateFilename(primary)}
              </div>
              {hasTitle && (
                <div className="text-xs text-muted-foreground truncate" title={row.original.filename}>
                  {truncateFilename(row.original.filename)}
                </div>
              )}
              {draggable && (
                <div className="truncate text-[10px] text-muted-foreground/70">
                  {selectable ? "拖到上方投放区，或点一下选中" : "拖到视频行的封面格即可绑定"}
                </div>
              )}
            </div>
          </div>
        )
      },
    },
    ...(view === "video" || view === "all" ? [{
      id: "cover_attachment",
      header: () => <span className="text-[10px] uppercase tracking-wider">封面附属</span>,
      columns: [
        {
          id: "cover",
          header: "封面",
          size: 128,
          cell: ({ row }) => (
            row.original.type === "image"
              ? <span className="text-xs text-foreground/30">—</span>
              : <MaterialCoverCell
                  material={row.original}
                  onCoverChange={handleCoverChange}
                  onEdit={(material) => { setSelectedPreset("default"); setSelectedMaterial(material) }}
                  coverCandidates={coverCandidates}
                />
          ),
        },
        {
          id: "cover_ratio",
          header: "比例",
          size: 84,
          cell: ({ row }) => <MaterialCoverRatioCell material={row.original} />,
        },
      ],
    } satisfies ColumnDef<Material>] : []),
    {
      accessorKey: "filesize",
      header: "大小",
      size: 62,
      cell: ({ row }) => <span className="text-muted-foreground">{(row.original.filesize || 0).toFixed(2)} MB</span>,
    },
    {
      accessorKey: "duration",
      header: "时长",
      size: 58,
      cell: ({ row }) => <span className="text-muted-foreground">{formatDuration(row.original.duration)}</span>,
    },
    {
      id: "resolution",
      header: "分辨率",
      size: 112,
      cell: ({ row }) => <span className="text-muted-foreground">{formatResolution(row.original)}</span>,
    },
    {
      accessorKey: "uploadTime",
      header: "上传时间",
      size: 106,
      cell: ({ row }) => <span className="text-muted-foreground text-xs">{row.original.uploadTime?.split('T')[0]}</span>,
    },
    {
      accessorKey: "status",
      header: "状态",
      size: 92,
      cell: ({ row }) => (
        <Badge
          variant={row.original.status === "published" ? "secondary" : "default"}
          className="rounded-md text-xs font-normal"
        >
          {row.original.status === "published" ? "已发布" : "待发布"}
        </Badge>
      ),
    },
    {
      accessorKey: "group",
      header: "分组",
      size: 84,
      cell: ({ row }) => (
        row.original.group ? (
          <Badge variant="outline" title={row.original.group} className="max-w-full truncate rounded-md text-xs border-border/70 text-foreground/70">
            {row.original.group}
          </Badge>
        ) : <span className="text-xs text-foreground/30">-</span>
      ),
    },
    {
      id: "actions",
      header: () => <div className="text-right">操作</div>,
      size: 196,
      cell: ({ row }) => (
        <div className="flex justify-end gap-2">
          {view === "cover" && (
            <Button
              size="sm"
              variant="secondary"
              className="h-8 px-3 rounded-lg bg-black hover:bg-accent/60 text-foreground border border-border/40"
              onClick={() => setAttachSource(row.original)}
            >
              <Link2 className="h-3.5 w-3.5 mr-1.5" />
              挂到视频
            </Button>
          )}
          {isBindableCoverMaterial(row.original) && (
            // 拖拽把手：任何分栏里，只要是图片素材（封面素材或图片素材）就能拖到视频行的「封面」格
            <span
              draggable
              onDragStart={(event) => writeCoverDragData(event, row.original)}
              title="拖到视频行的「封面」格即可绑定"
              aria-label="拖动这张图到视频行的封面格绑定"
              className="flex h-8 w-8 cursor-grab items-center justify-center rounded-lg border border-border/60 text-foreground/50 transition-colors hover:border-border hover:text-foreground active:cursor-grabbing"
              role="button"
              tabIndex={0}
            >
              <GripVertical className="h-4 w-4" />
            </span>
          )}
          <MaterialPresetMenu materialId={String(row.original.id)} onEdit={id => { setSelectedPreset(id); setSelectedMaterial(row.original) }} />
          <Button size="sm" variant="ghost" className="h-8 px-2 text-foreground/70 hover:text-foreground" onClick={() => setPreviewMaterial(row.original)}>
            预览
          </Button>
          <Button
            size="sm"
            variant="secondary"
            className="h-8 px-3 rounded-lg bg-black hover:bg-accent/60 text-foreground border border-border/40"
            onClick={() => { setSelectedPreset("default"); setSelectedMaterial(row.original) }}
          >
            <FileText className="h-3.5 w-3.5 mr-1.5" />
            编辑详情
          </Button>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button size="icon" variant="ghost" className="h-8 w-8 text-foreground/40 hover:text-white hover:bg-black">
                <Trash2 className="h-4 w-4" />
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>确认删除？</AlertDialogTitle>
                <AlertDialogDescription>此操作无法撤销。</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>取消</AlertDialogCancel>
                <AlertDialogAction onClick={() => handleDelete(row.original.id)}>删除</AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      ),
    },
  ]

  return (
    <div className="mx-auto flex h-full max-w-[1440px] flex-col space-y-5 px-4 py-4 md:px-6 md:py-5">
      <PageHeader
        eyebrow="PRISM / ASSET REGISTRY"
        title={view === "image" ? "图片素材" : view === "video" ? "视频素材" : view === "cover" ? "封面素材" : "素材管理"}
        description={
          view === "cover"
            ? "封面素材行可拖到下方「拖到这里的视频」投放区里绑定；也可以先点选一张封面，再点投放区里的视频"
            : view === "image"
              ? "图片素材也能当视频封面：拖到视频行的「封面」格，或在视频行的封面格里点「从素材绑定」"
              : view === "video"
                ? "视频行 + 可拖的封面素材/图片素材行：把图片素材行拖到视频行的「封面」格即可绑定"
                : view === "all"
                  ? "封面素材/图片素材行可以直接拖到视频行的「封面」格绑定，也可以在封面格里点「从素材绑定」"
                  : undefined
        }
        actions={
          <div className="flex gap-3">
            <Button
              variant="outline"
              className="rounded-xl border-border/70 bg-black hover:bg-accent/50"
              onClick={handleSync}
              disabled={isSyncing}
            >
              <RefreshCw className={cn("mr-2 h-4 w-4", isSyncing && "animate-spin")} />
              {isSyncing ? "同步中..." : "同步文件"}
            </Button>

            <Dialog open={uploadDialogOpen} onOpenChange={setUploadDialogOpen}>
              {/* ... dialog content remains same ... */}
              <DialogTrigger asChild>
                <Button className="rounded-xl bg-primary hover:bg-primary/90 text-primary-foreground shadow-lg shadow-primary/20">
                  <UploadCloud className="mr-2 h-4 w-4" />
                  上传素材
                </Button>
              </DialogTrigger>
              <DialogContent className="max-w-2xl max-h-[80vh] border-border/70 bg-card text-foreground flex flex-col">
                <DialogHeader>
                  <DialogTitle>上传素材</DialogTitle>
                  <DialogDescription>支持批量上传视频文件，自动提取元数据。</DialogDescription>
                </DialogHeader>
                <div className="flex-1 overflow-y-auto py-3 space-y-6 px-1">
                  <FileUpload onChange={setFilesToUpload} />

                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <Label className="text-sm font-medium text-foreground/90">分组设置</Label>
                      {!showGroupManager && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                          onClick={() => setShowGroupManager(true)}
                        >
                          管理分组
                        </Button>
                      )}
                    </div>

                    <div className="rounded-xl border border-border/70 bg-card p-4 space-y-4">
                      <div className="flex gap-3">
                        <div className="flex-1 min-w-0">
                          <Select value={uploadGroup} onValueChange={(v) => setUploadGroup(v)}>
                            <SelectTrigger className="h-10 bg-card border-border/70 text-sm focus:ring-0 focus:border-primary/50 transition-colors">
                              <SelectValue placeholder="选择分组..." />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="none">无分组</SelectItem>
                              {uploadGroupOptions.map((g) => (
                                <SelectItem key={g} value={g}>{g}</SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>
                        <Button
                          type="button"
                          variant="secondary"
                          className="h-10 px-3 bg-black hover:bg-accent/50 text-foreground border border-border/40"
                          onClick={() => setShowNewGroup(v => !v)}
                        >
                          <Plus className={cn("h-4 w-4 transition-transform", showNewGroup ? "rotate-45" : "")} />
                          <span className="ml-2">新建</span>
                        </Button>
                      </div>

                      {showNewGroup && (
                        <div className="flex items-center gap-2 animate-in slide-in-from-top-2 fade-in duration-200">
                          <Input
                            placeholder="输入新分组名称"
                            value={newGroupName}
                            onChange={(e) => setNewGroupName(e.target.value)}
                            className="h-10 bg-card border-border/70 text-sm"
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                const name = newGroupName.trim()
                                if (!name) return
                                setLocalGroupOptions((prev) => (prev.includes(name) ? prev : [name, ...prev]))
                                setUploadGroup(name)
                                setShowNewGroup(false)
                                setNewGroupName("")
                              }
                            }}
                          />
                          <Button
                            type="button"
                            className="h-10 px-4 whitespace-nowrap"
                            onClick={() => {
                              const name = newGroupName.trim()
                              if (!name) return
                              setLocalGroupOptions((prev) => (prev.includes(name) ? prev : [name, ...prev]))
                              setUploadGroup(name)
                              setShowNewGroup(false)
                              setNewGroupName("")
                            }}
                          >
                            确认添加
                          </Button>
                        </div>
                      )}

                      {showGroupManager && (
                        <div className="pt-2 border-t border-border/40 space-y-3 animate-in fade-in duration-300">
                          <div className="flex items-center justify-between">
                            <span className="text-xs text-foreground/40">已创建 {uploadGroupOptions.length} 个分组</span>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setShowGroupManager(false)}
                              className="h-6 px-2 text-xs text-foreground/40 hover:text-foreground"
                            >
                              收起
                            </Button>
                          </div>

                          <ScrollArea className="h-[240px] pr-3">
                            <div className="space-y-2">
                              {uploadGroupOptions.length === 0 ? (
                                <div className="text-center py-8 text-foreground/20 text-sm border border-dashed border-border/70 rounded-lg">暂无分组</div>
                              ) : (
                                uploadGroupOptions.map((g) => {
                                  const backendGroup = groupOptions.includes(g)
                                  const isEditing = editingGroup === g
                                  return (
                                    <div
                                      key={g}
                                      className="group flex items-center justify-between p-2 rounded-lg bg-card/20 hover:bg-card/40 border border-border/40 hover:border-border/70 transition-all"
                                    >
                                      {isEditing ? (
                                        <div className="flex items-center gap-2 flex-1 w-full">
                                          <Input
                                            value={editingGroupName}
                                            onChange={(e) => setEditingGroupName(e.target.value)}
                                            className="h-8 text-sm bg-card/40 border-primary/50 focus:border-primary"
                                            autoFocus
                                          />
                                          <Button
                                            size="sm"
                                            className="h-8 w-8 p-0 shrink-0"
                                            disabled={groupActionBusy}
                                            onClick={async () => {
                                              const to = editingGroupName.trim()
                                              const from = g.trim()
                                              if (!to || to === from) {
                                                setEditingGroup(null)
                                                setEditingGroupName("")
                                                return
                                              }
                                              setGroupActionBusy(true)
                                              try {
                                                if (backendGroup) {
                                                  const res = await fetch("/api/files/groups/rename", {
                                                    method: "POST",
                                                    headers: { "Content-Type": "application/json" },
                                                    body: JSON.stringify({ from, to }),
                                                  })
                                                  if (!res.ok) throw new Error(await res.text())
                                                  await refetch()
                                                }
                                                setLocalGroupOptions((prev) => {
                                                  const next = prev.filter((x) => x !== from)
                                                  return next.includes(to) ? next : [to, ...next]
                                                })
                                                setUploadGroup((cur) => (cur === from ? to : cur))
                                              } catch (e) {
                                                toast({ variant: "destructive", title: "失败", description: "重命名失败" })
                                              } finally {
                                                setGroupActionBusy(false)
                                                setEditingGroup(null)
                                                setEditingGroupName("")
                                              }
                                            }}
                                          >
                                            <Sparkles className="h-3.5 w-3.5" />
                                          </Button>
                                          <Button
                                            size="sm"
                                            variant="ghost"
                                            className="h-8 w-8 p-0 shrink-0 text-muted-foreground hover:text-foreground"
                                            onClick={() => {
                                              setEditingGroup(null)
                                              setEditingGroupName("")
                                            }}
                                          >
                                            <X className="h-3.5 w-3.5" />
                                          </Button>
                                        </div>
                                      ) : (
                                        <>
                                          <div className="flex items-center gap-2 min-w-0 flex-1">
                                            <span className="text-sm text-foreground/80 truncate font-medium">{g}</span>
                                            {!backendGroup && (
                                              <span className="shrink-0 text-[10px] px-1.5 py-0.5 rounded bg-black text-foreground/30 border border-border/40">
                                                本地
                                              </span>
                                            )}
                                          </div>
                                          <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                                            <Button
                                              type="button"
                                              variant="ghost"
                                              size="icon"
                                              className="h-7 w-7 text-foreground/40 hover:text-foreground hover:bg-accent/50"
                                              onClick={() => {
                                                setEditingGroup(g)
                                                setEditingGroupName(g)
                                              }}
                                            >
                                              <Wand2 className="h-3.5 w-3.5" />
                                            </Button>
                                            <Button
                                              type="button"
                                              variant="ghost"
                                              size="icon"
                                              className="h-7 w-7 text-foreground/40 hover:text-white hover:bg-black"
                                              disabled={groupActionBusy}
                                              onClick={async () => {
                                                if (!confirm(`确认删除分组：${g} ？`)) return
                                                setGroupActionBusy(true)
                                                try {
                                                  if (backendGroup) {
                                                    await fetch("/api/files/groups/delete", {
                                                      method: "POST",
                                                      headers: { "Content-Type": "application/json" },
                                                      body: JSON.stringify({ name: g }),
                                                    })
                                                    await refetch()
                                                  }
                                                  setLocalGroupOptions((prev) => prev.filter((x) => x !== g))
                                                  setUploadGroup((cur) => (cur === g ? "none" : cur))
                                                } catch (e) {
                                                  toast({ variant: "destructive", title: "错误", description: "删除失败" })
                                                } finally {
                                                  setGroupActionBusy(false)
                                                }
                                              }}
                                            >
                                              <Trash2 className="h-3.5 w-3.5" />
                                            </Button>
                                          </div>
                                        </>
                                      )}
                                    </div>
                                  )
                                })
                              )}
                            </div>
                          </ScrollArea>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
                <DialogFooter>
                  <Button variant="ghost" onClick={() => setUploadDialogOpen(false)}>取消</Button>
                  <Button onClick={handleUpload} disabled={uploading || !filesToUpload.length}>
                    {uploading ? "上传中..." : "开始上传"}
                  </Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </div>
        }
      />

      {/* Filter Toolbar */}
      <Card className="flex-1 border-border/70 bg-card flex flex-col min-h-0 shadow-none">
        <CardHeader className="flex-shrink-0 border-b border-border/60 pb-4">
          <div className="flex flex-col md:flex-row gap-4 justify-between items-center">
            <div className="flex items-center gap-2 bg-card p-1 rounded-xl border border-border/70">
              <Tabs value={statusFilter} onValueChange={(v) => setStatusFilter(v as any)} className="w-full">
                <TabsList className="h-8 rounded-sm bg-background border border-border/70 backdrop-blur-sm">
                  <TabsTrigger value="all" className="rounded-sm text-xs text-foreground/70 data-[state=active]:bg-foreground/90 data-[state=active]:text-background transition-colors">
                    全部
                  </TabsTrigger>
                  <TabsTrigger value="pending" className="rounded-sm text-xs text-foreground/70 data-[state=active]:bg-foreground/90 data-[state=active]:text-background transition-colors">
                    待发布
                  </TabsTrigger>
                  <TabsTrigger value="published" className="rounded-sm text-xs text-foreground/70 data-[state=active]:bg-foreground/90 data-[state=active]:text-background transition-colors">
                    已发布
                  </TabsTrigger>
                </TabsList>
              </Tabs>
            </div>
            <div className="flex gap-3 w-full md:w-auto items-center">
              <div className="flex items-center gap-2 bg-card border border-border/70 px-2.5 h-8">
                <span className="text-[11px] text-muted-foreground">分组</span>
                <Select value={groupFilter} onValueChange={(v) => setGroupFilter(v)}>
                  <SelectTrigger className="bg-transparent border-0 h-7 px-1.5 text-xs text-foreground/80">
                    <SelectValue placeholder="全部分组" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部分组</SelectItem>
                    <SelectItem value="none">未分组</SelectItem>
                    {groupOptions.map(g => (
                      <SelectItem key={g} value={g}>{g}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="flex gap-2 w-full md:w-auto">
                <Input
                  placeholder="搜索素材..."
                  value={keyword}
                  onChange={e => setKeyword(e.target.value)}
                  className="h-8 bg-card border-border/70 min-w-[200px] text-xs"
                />
              </div>
            </div>
          </div>
        </CardHeader>
        <CardContent className="flex-1 min-h-0 overflow-hidden p-0">
          <ScrollArea className="h-full">
            <div className="p-4 pt-0">
              {selectedIds.size > 0 && (
                <div className="mb-3 flex items-center gap-3 p-2.5 bg-black border border-border">
                  <span className="text-xs text-foreground/80">
                    已选择 {selectedIds.size} 个素材
                  </span>
                  <div className="flex items-center gap-2">
                    <Select
                      value={bulkGroup || "__none__"}
                      onValueChange={(v) => setBulkGroup(v === "__none__" ? "" : v)}
                    >
                      <SelectTrigger className="h-7 w-[150px] bg-card border-border/70 text-xs">
                        <SelectValue placeholder="选择分组" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__none__">移出分组</SelectItem>
                        {groupOptions.map(g => (
                          <SelectItem key={g} value={g}>{g}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Button size="sm" variant="secondary" onClick={() => void handleBatchGroup()}>
                      应用分组
                    </Button>
                  </div>
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button size="sm" variant="destructive" className="ml-auto">
                        <Trash2 className="h-4 w-4 mr-2" />
                        批量删除
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>确认批量删除？</AlertDialogTitle>
                        <AlertDialogDescription>将删除 {selectedIds.size} 个素材，此操作无法撤销。</AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={handleBatchDelete}>确认删除</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                </div>
              )}
              {/* 封面分栏才有：本分栏列表里没有视频行，靠这块投放区接住拖过来的封面 */}
              {view === "cover" && (
                <CoverDropZone
                  videos={dropZoneVideos}
                  selectedSource={dropSource}
                  busy={attachBusy}
                  onBind={(sourceId, videoId) => void handleDropBind(sourceId, videoId)}
                  onClearSelection={() => {
                    setAttachSource(null)
                    setSelectedIds(new Set())
                    setIsAllSelected(false)
                  }}
                />
              )}
              <DataTable columns={columns} data={filteredMaterials} pageSize={10} fitColumns />
            </div>
          </ScrollArea>
        </CardContent>
      </Card>

      {/* Edit Sheet */}
      <MaterialEditorSheet
        open={!!selectedMaterial}
        onOpenChange={(open) => !open && setSelectedMaterial(null)}
        material={selectedMaterial}
        initialPresetId={selectedPreset}
        groupOptions={groupOptions}
        onSave={async (updatedData) => {
          if (!selectedMaterial) return
          try {
            // 检查文件名是否改变
            const filenameChanged = updatedData.filename && updatedData.filename !== selectedMaterial.filename

            // 如果文件名改变，使用重命名 API
            if (filenameChanged) {
              const renameResponse = await fetch(`/api/files/${encodeURIComponent(selectedMaterial.id)}/rename`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  new_filename: updatedData.filename,
                  update_disk_file: updatedData.updateDiskFile !== false // 默认 true
                })
              })

              if (!renameResponse.ok) {
                const errorData = await renameResponse.json().catch(() => ({}))
                throw new Error(errorData.detail || '文件重命名失败')
              }
            }

            // 更新其他元数据
            const response = await fetch(`/api/files/${encodeURIComponent(selectedMaterial.id)}`, {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                title: updatedData.title,
                description: updatedData.description,
                tags: updatedData.tags,
                note: updatedData.note,
                group_name: updatedData.group === 'none' ? null : updatedData.group,
                cover_image: updatedData.cover_image
              })
            })
            if (!response.ok) throw new Error('update failed')

            if (!updatedData.autoSave) toast({
              variant: 'success',
              title: '已保存',
              description: filenameChanged ? '素材信息和文件名已更新' : '素材信息已更新'
            })
            if (!updatedData.autoSave) setSelectedMaterial(null)
            if (updatedData.autoSave) {
              setMaterials(prev => prev.map(item => item.id === selectedMaterial.id ? {
                ...item, title: updatedData.title, description: updatedData.description,
                tags: updatedData.tags, note: updatedData.note, cover_image: updatedData.cover_image,
                ...(updatedData.filename ? { filename: updatedData.filename } : {}),
              } : item))
            } else {
              await refetch()
            }
          } catch (error: any) {
            toast({
              variant: 'destructive',
              title: '保存失败',
              description: error.message || '请稍后重试'
            })
            throw error
          }
        }}
      />

      {/* 挂到视频：把封面素材设为某个视频的主封面 */}
      <Dialog open={!!attachSource} onOpenChange={(open) => { if (!open) setAttachSource(null) }}>
        <DialogContent className="max-w-[460px] bg-card border-border">
          <DialogHeader>
            <DialogTitle>挂到视频</DialogTitle>
            <DialogDescription>
              选一个视频，把「{attachSource?.filename ?? ""}」设为它的主封面。
            </DialogDescription>
          </DialogHeader>
          <div className="max-h-[320px] overflow-y-auto rounded-lg border border-border/60">
            {videoOptions.length === 0 ? (
              <p className="p-3 text-xs text-muted-foreground">还没有视频素材。</p>
            ) : (
              videoOptions.map(video => (
                <button
                  key={video.id}
                  type="button"
                  disabled={attachBusy}
                  onClick={() => void handleAttachCover(video.id)}
                  className="flex w-full items-center justify-between gap-3 border-b border-border/40 px-3 py-2 text-left text-xs last:border-b-0 hover:bg-accent/40 disabled:opacity-50"
                >
                  <span className="truncate" title={video.filename}>{video.filename}</span>
                  <span className="shrink-0 text-[11px] text-muted-foreground">
                    {attachBusy ? "处理中…" : "设为封面"}
                  </span>
                </button>
              ))
            )}
          </div>
          <DialogFooter>
            <Button variant="secondary" onClick={() => setAttachSource(null)}>取消</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Preview Dialog */}
      <Dialog open={!!previewMaterial} onOpenChange={(open) => !open && setPreviewMaterial(null)}>
        <DialogContent className="max-w-[820px] w-[820px] h-auto bg-card border-border p-0 overflow-hidden gap-0">
          <DialogHeader className="sr-only">
            <DialogTitle>素材预览</DialogTitle>
          </DialogHeader>
          {previewMaterial && (
            <div className="relative w-full h-full flex items-center justify-center bg-card">
              {(() => {
                const previewSrc = getPreviewUrl(previewMaterial)
                const poster = toFileUrl(previewMaterial.cover_image) || videoFrames[previewMaterial.id] || ""
                if (isImageFile(previewMaterial.filename)) {
                  return (
                    <img
                      src={previewSrc}
                      alt={previewMaterial.title || previewMaterial.filename}
                      className="block max-w-full max-h-[80vh] object-contain bg-card shadow-2xl"
                    />
                  )
                }
                return (
                  <video
                    key={previewSrc}
                    src={previewSrc}
                    poster={poster || undefined}
                    controls
                    preload="metadata"
                    className="w-full max-h-[80vh] object-contain bg-card block shadow-2xl"
                    autoPlay
                  />
                )
              })()}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}

export default function MaterialsPage({ view = "all" }: { view?: MaterialView }) {
  return (
    <Suspense fallback={<div className="p-8 text-muted-foreground">Loading...</div>}>
      <MaterialsPageContent view={view} />
    </Suspense>
  )
}
