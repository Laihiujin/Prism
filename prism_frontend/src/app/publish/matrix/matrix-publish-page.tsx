"use client"

import { PlatformAccountPicker } from "@/components/publish/platform-account-picker"
import { useState, useMemo, useCallback, useEffect } from "react"
import type { ReactNode } from "react"
import Image from "next/image"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import {
  Save,
  Send,
  Loader2,
  Check,
  RefreshCcw,
  Plus,
  Search,
  Settings,
  Sparkles,
  X,
  ShieldCheck,
  Video,
  Hash,
  AtSign,
  Edit2,
  Trash2
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { useToast } from "@/components/ui/use-toast"
import { Switch } from "@/components/ui/switch"
import { accountsResponseSchema, frontendMaterialsResponseSchema, type Account, type Material } from "@/lib/schemas"
import { fetcher } from "@/lib/api"
import { cn } from "@/lib/utils"
import { DatePicker } from "@/components/ui/date-picker"
import { TimePicker } from "@/components/ui/time-picker"
import { Badge } from "@/components/ui/badge"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Pagination } from "@/components/ui/pagination"
// 🆕 NEW: Import new components
import AssignmentStrategySelector from "./components/AssignmentStrategySelector"
import IntervalTimelinePreview from "./components/IntervalTimelinePreview"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { PublishBreadcrumb } from "@/components/publish/publish-breadcrumb"
import { PageHeader } from "@/components/layout/page-scaffold"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { PlatformSelector, PlatformKey, PLATFORMS } from "../components/PlatformSelector"
import { DouyinConfig, KuaishouConfig, XhsConfig, BilibiliConfig, VideoChannelConfig, TwitterConfig } from "../components/PlatformConfigs"
import { MaterialMetadataEditor } from "../components/MaterialMetadataEditor"
import { PlatformMetadataAdapter } from "@/lib/platform-metadata-adapter"
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select"
import { backendBaseUrl } from "@/lib/env"

// 平台配置
const PLATFORM_CODE_MAP: Record<PlatformKey, number> = {
  douyin: 3,
  kuaishou: 4,
  xiaohongshu: 1,
  bilibili: 5,
  channels: 2,
  tiktok: 6,
  youtube: 7,
  twitter: 9,
}

type IntervalMode = "account_first" | "video_first"

const INTERVAL_OPTIONS: {
  key: IntervalMode
  title: string
  description: string
  preview: { time: string, slots: string[] }[]
}[] = [
    {
      key: "account_first",
      title: "按账号&视频间隔发布",
      description: "各个账号开始发视频时间不同，多条视频在账号内也做间隔",
      preview: [
        { time: "08:00", slots: ["视频1", "", ""] },
        { time: "08:05", slots: ["", "视频2", ""] },
        { time: "08:10", slots: ["视频4", "", "视频3"] },
        { time: "08:15", slots: ["", "", "视频6"] },
      ]
    },
    {
      key: "video_first",
      title: "按视频间隔发布",
      description: "每个账号按设定时间同时发布，多条视频在账号内按间隔顺序发布",
      preview: [
        { time: "08:00", slots: ["视频1", "视频2", "视频3"] },
        { time: "08:05", slots: ["视频4", "视频5", "视频6"] },
        { time: "08:10", slots: ["视频7", "视频8", "视频9"] },
        { time: "08:15", slots: ["视频10", "视频11", "视频12"] },
      ]
    }
  ]

const PREVIEW_ACCOUNTS = ["A账号", "B账号", "C账号"]
const PREVIEW_COLORS = [
  "bg-black border-border text-white",
  "bg-black border-border text-white",
  "bg-black border-border text-white"
]

interface PublishPlan {
  name: string
  platforms: PlatformKey[]
  accounts: string[]  // account IDs
  materials: string[] // material IDs
  title: string
  tags: string[]
  coverPath?: string // 封面路径
  publishTiming: "immediate" | "scheduled"
  intervalControlEnabled: boolean
  intervalMode: IntervalMode
  intervalSeconds: number // 发布间隔（秒），后端默认 300
  randomOffsetSeconds: number // 相邻批次间隔浮动（±秒），0=不随机
  scheduleEnabled: boolean
  scheduleDate?: string
  scheduleTime?: string
  videosPerDay: number
  verificationCode?: string // 验证码
  // 🆕 NEW: Assignment strategy fields
  assignmentStrategy: "one_per_account" | "all_per_account" | "cross_platform_all" | "per_platform_custom"
  onePerAccountMode: "random" | "round_robin" | "sequential"
  perPlatformOverrides?: Record<string, string>
  // 🆕 NEW: Deduplication fields
  allowDuplicatePublish: boolean
  dedupWindowDays: number
  // 扩展字段，用于存储各平台特有配置（暂未持久化到后端）
  platformSettings?: Record<string, any>
  platformConfigEnabled?: Partial<Record<PlatformKey, boolean>>
  // 🆕 NEW: 抖音发布选项
  declaration?: string
  location?: string
  randomCover?: boolean
  miniprogramLink?: string
  miniprogramTitle?: string
  // 🆕 NEW: AI 多组标签/话题
  aiGroupCount: number       // 批量AI生成为每个素材生成几组差异化标题+话题（1=兼容旧行为）
  tagsOnlyGroups: boolean    // True：各组只换话题、标题复用第1组
  useAiTagGroups: boolean    // 发布时让不同账号自动使用不同组（按账号轮转）
}

// 这三个平台默认只存草稿：配置面板未开启或开关未写入时，提交也不能变成真实发布。
function withDraftDefault(enabled: Record<string, any>, platforms: readonly string[]) {
  const result = { ...enabled }
  for (const platform of ["douyin", "bilibili", "channels"]) {
    if (!platforms.includes(platform)) continue
    result[platform] = { ...(result[platform] || {}), save_as_draft: result[platform]?.save_as_draft ?? true }
    if (platform === "channels") result[platform].action = result[platform].action || "draft"
  }
  return result
}

export default function PublishPage({ initialPlatform }: { initialPlatform?: PlatformKey }) {
  const { toast } = useToast()
  const queryClient = useQueryClient()
  const [isStatusChecking, setIsStatusChecking] = useState(false)
  const [accountSource, setAccountSource] = useState<"internal" | "dispatch">("internal")

  const toBackendFileUrl = useCallback((raw?: string) => {
    if (!raw) return ""
    if (raw.startsWith("http")) return raw
    if (raw.startsWith("/getFile")) return `${backendBaseUrl}${raw}`
    return `${backendBaseUrl}/getFile?filename=${encodeURIComponent(raw)}`
  }, [])

  const handleStatusCheck = async () => {
    setIsStatusChecking(true)
    try {
      const res = await fetch("/api/accounts/deep-sync", { method: "POST" })
      const data = await res.json()
      if (data.success) {
        const stats = data.data
        toast({
          title: "Status check done",
          description: `Checked ${stats?.checked || 0} accounts - Valid ${stats?.valid || 0} - Expired ${stats?.expired || 0}`
        })
        queryClient.invalidateQueries({ queryKey: ["accounts"] })
      } else {
        toast({ title: "Status check failed", description: data.error, variant: "destructive" })
      }
    } catch (e) {
      toast({ title: "Status check error", description: String(e), variant: "destructive" })
    } finally {
      setIsStatusChecking(false)
    }
  }

  const [isMaintaining, setIsMaintaining] = useState(false)

  const handleMaintenance = async () => {
    setIsMaintaining(true)
    try {
      const res = await fetch("/api/accounts/maintenance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}) // 维护所有账号
      })
      const data = await res.json()
      if (data.success) {
        const stats = data.data
        toast({
          title: "维护完成",
          description: `成功: ${stats.success}, 过期: ${stats.expired}, 出错: ${stats.error} `
        })
        queryClient.invalidateQueries({ queryKey: ["accounts"] })
      } else {
        toast({ title: "维护失败", description: data.error, variant: "destructive" })
      }
    } catch (e) {
      toast({ title: "维护出错", description: String(e), variant: "destructive" })
    } finally {
      setIsMaintaining(false)
    }
  }

  // 获取账号和素材
  const { data: accountsData, error: accountsError, isLoading: accountsLoading } = useQuery({
    queryKey: ["accounts"],
    queryFn: () => fetcher("/api/accounts?limit=1000", accountsResponseSchema),
    refetchInterval: 10000, // 每10秒自动刷新
  })

  const { data: materialsData } = useQuery({
    queryKey: ["materials"],
    queryFn: () => fetcher("/api/materials", frontendMaterialsResponseSchema),
    refetchInterval: 15000, // 每15秒自动刷新
  })

  const accounts = useMemo(() => {
    if (Array.isArray(accountsData)) return accountsData as Account[]
    if (Array.isArray((accountsData as any)?.data)) return (accountsData as any).data as Account[]
    return []
  }, [accountsData])

  const materials = useMemo(() => {
    const list = Array.isArray((materialsData as any)?.data?.data)
      ? (materialsData as any).data.data
      : Array.isArray((materialsData as any)?.data)
        ? (materialsData as any).data
        : []
    return (list as Material[]).filter((m) => m.status === "pending" && (m as any).type !== "image")
  }, [materialsData])

  // 表单状态
  const [plan, setPlan] = useState<PublishPlan>({
    name: "",
    platforms: initialPlatform ? [initialPlatform] : [],
    accounts: [],
    materials: [],
    title: "",
    tags: [],
    coverPath: "",
    publishTiming: "immediate",
    intervalControlEnabled: false,
    intervalMode: "account_first",
    intervalSeconds: 300,
    randomOffsetSeconds: 0,
    scheduleEnabled: false,
    videosPerDay: 1,
    // 🆕 NEW: Assignment strategy defaults
    assignmentStrategy: "all_per_account",
    onePerAccountMode: "random",
    perPlatformOverrides: {},
    // 🆕 NEW: Deduplication defaults
    allowDuplicatePublish: false,
    dedupWindowDays: 7,
    platformSettings: {},
    platformConfigEnabled: {},
    // 🆕 NEW: 抖音发布选项 默认值
    declaration: "",
    location: "",
    randomCover: false,
    miniprogramLink: "",
    miniprogramTitle: "",
    // 🆕 NEW: AI 多组标签/话题 默认值
    aiGroupCount: 1,
    tagsOnlyGroups: false,
    useAiTagGroups: false,
  })

  const [materialPickerOpen, setMaterialPickerOpen] = useState(false)
  const [materialKeyword, setMaterialKeyword] = useState("")
  const [editingMaterialId, setEditingMaterialId] = useState<string | null>(null)
  const [firstFrameById, setFirstFrameById] = useState<Record<string, string>>({})
  const [accountDrawerOpen, setAccountDrawerOpen] = useState(false)
  const [accountSearchKeyword, setAccountSearchKeyword] = useState("")

  // 分页状态
  const [currentPage, setCurrentPage] = useState(1)
  const itemsPerPage = 5

  // 账号抽屉分页状态
  const [accountDrawerPage, setAccountDrawerPage] = useState(1)
  const accountDrawerPerPage = 20

  // 素材元数据状态
  interface MaterialMetadata {
    title?: string
    description?: string
    tags?: string[]
    cover_image?: string | null
    // legacy
    coverPath?: string | null
  }

  const ensureFirstFrames = useCallback(async (ids: string[]) => {
    const need = ids.filter((id) => id && !firstFrameById[id])
    if (need.length === 0) return

    // Batch processing with concurrency limit (5 at a time)
    const BATCH_SIZE = 5
    const results: Array<{ id: string; path: string } | null> = []

    for (let i = 0; i < need.length; i += BATCH_SIZE) {
      const batch = need.slice(i, i + BATCH_SIZE)
      try {
        const batchResults = await Promise.all(
          batch.map(async (id) => {
            try {
              const resp = await fetch(`/api/v1/files/${encodeURIComponent(id)}/first-frame`)
              if (!resp.ok) return null
              const data = await resp.json()
              const p = data?.data?.first_frame_path
              return p ? { id, path: String(p) } : null
            } catch {
              return null
            }
          })
        )
        results.push(...batchResults)

        // Update state after each batch for progressive loading
        const batchNext: Record<string, string> = {}
        for (const r of batchResults) {
          if (r?.id && r.path) batchNext[r.id] = r.path
        }
        if (Object.keys(batchNext).length > 0) {
          setFirstFrameById((prev) => ({ ...prev, ...batchNext }))
        }
      } catch {
        // ignore batch error
      }
    }
  }, [firstFrameById])

  useEffect(() => {
    if (plan.materials.length === 0) return
    ensureFirstFrames(plan.materials.map(String))
  }, [plan.materials, ensureFirstFrames])

  useEffect(() => {
    if (!materialPickerOpen) return
    const visible = materials
      .filter((m) => m.filename.toLowerCase().includes(materialKeyword.toLowerCase()))
      .slice(0, 32)
      .map((m) => String(m.id))
    if (visible.length === 0) return
    ensureFirstFrames(visible)
  }, [materialPickerOpen, materialKeyword, materials, ensureFirstFrames])
  const [materialMetadata, setMaterialMetadata] = useState<Record<string, MaterialMetadata>>({})
  const [isGeneratingAI, setIsGeneratingAI] = useState(false)

  const parseTagString = useCallback((raw: any): string[] => {
    if (!raw) return []
    if (Array.isArray(raw)) return raw.map((t) => String(t).trim()).filter(Boolean)
    if (typeof raw !== "string") return []
    const s = raw.trim()
    if (!s) return []
    try {
      const parsed = JSON.parse(s)
      if (Array.isArray(parsed)) return parsed.map((t) => String(t).trim()).filter(Boolean)
    } catch {
      // ignore
    }
    return s
      .split(/[\s,，]+/g)
      .map((t) => t.replace(/^#/, "").trim())
      .filter(Boolean)
  }, [])

  const formatSizeMb = useCallback((value: any): string => {
    const n = typeof value === "number" ? value : Number(String(value || "").replace(/mb$/i, "").trim())
    return Number.isFinite(n) ? n.toFixed(2) : "0.00"
  }, [])

  const formatDuration = useCallback((seconds: any): string => {
    const n = typeof seconds === "number" ? seconds : Number(seconds)
    if (!Number.isFinite(n) || n <= 0) return "-"
    const total = Math.round(n)
    const m = Math.floor(total / 60)
    const s = total % 60
    return m > 0 ? `${m}:${String(s).padStart(2, "0")}` : `${s}s`
  }, [])

  const normalizeTags = useCallback((raw: any): string[] => {
    const items = Array.isArray(raw)
      ? raw.map(tag => String(tag || "").trim())
      : String(raw || "").split(/[\s,，]+/).map(tag => tag.trim())
    const unique: string[] = []
    for (const item of items) {
      const cleaned = item.replace(/^#/, "").trim()
      if (cleaned && !unique.includes(cleaned)) unique.push(cleaned)
    }
    return unique.slice(0, 4)
  }, [])

  // 将 DB 中已有的素材元数据（title/description/tags/cover）注入到编辑态，保证“素材管理/矩阵发布互通”
  useEffect(() => {
    if (!materials || materials.length === 0) return
    setMaterialMetadata((prev) => {
      const next = { ...prev }
      for (const m of materials) {
        const id = String((m as any).id)
        const existing = next[id] || {}
        const coverPath = (m as any).cover_image || (m as any).coverPath
        const title = (m as any).title
        const description = (m as any).description
        const tags = parseTagString((m as any).tags)

        next[id] = {
          ...existing,
          ...(existing.title ? {} : (title ? { title } : {})),
          ...(existing.description ? {} : (description ? { description } : {})),
          ...(existing.tags && existing.tags.length > 0 ? {} : (tags.length > 0 ? { tags } : {})),
          ...(existing.cover_image || existing.coverPath ? {} : (coverPath ? { cover_image: coverPath } : {})),
        }
      }
      return next
    })
  }, [materials, parseTagString])

  // 批量 AI 生成
  const handleBatchAIGenerate = async () => {
    if (selectedMaterialsList.length === 0) {
      toast({ title: "请先选择素材", variant: "destructive" })
      return
    }

    setIsGeneratingAI(true)
    try {
      // 🆕 多组标签/话题模式：走后端持久化接口（存 ai_tag_groups），
      // 单组模式保持旧的 /api/v1/ai/chat 直连（不落库，页面态即可）
      if (plan.aiGroupCount > 1) {
        const ids = selectedMaterialsList.map((m) => Number(m.id))
        const resp = await fetch("/api/v1/files/batch-generate-metadata", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            file_ids: ids,
            force_regenerate: true,
            platform: plan.platforms.length === 1 ? plan.platforms[0] : undefined,
            group_count: plan.aiGroupCount,
            tags_only_groups: Boolean(plan.tagsOnlyGroups),
          }),
        })
        const data = await resp.json()
        if (!resp.ok) {
          throw new Error(data?.detail || data?.message || "多组AI生成失败")
        }
        const okResults = (data?.results || []).filter((r: any) => r?.status === "success")
        if (okResults.length === 0) {
          throw new Error("多组AI生成未返回任何结果")
        }

        // 首个成功结果回填全局标题/标签（第 1 组）
        const first = okResults[0]
        const firstGroup = Array.isArray(first?.ai_tag_groups) && first.ai_tag_groups.length > 0
          ? first.ai_tag_groups[0]
          : null
        if (firstGroup?.title) {
          setPlan(prev => ({ ...prev, title: prev.title || String(firstGroup.title) }))
        }
        if (Array.isArray(firstGroup?.tags) && firstGroup.tags.length > 0) {
          setPlan(prev => ({ ...prev, tags: prev.tags.length > 0 ? prev.tags : normalizeTags(firstGroup.tags) }))
        }

        // 用第 1 组回填每个素材的编辑态（标题/话题即时可见）
        setMaterialMetadata(prev => {
          const next = { ...prev }
          okResults.forEach((res: any) => {
            const id = String(res.file_id)
            const g0 = Array.isArray(res?.ai_tag_groups) && res.ai_tag_groups.length > 0 ? res.ai_tag_groups[0] : null
            if (g0) {
              next[id] = {
                ...next[id],
                title: String(g0.title ?? ""),
                tags: normalizeTags(g0.tags),
              }
            }
          })
          return next
        })

        toast({
          title: "多组AI生成完成",
          description: `成功 ${okResults.length}/${selectedMaterialsList.length} 个素材，每组 ${plan.aiGroupCount} 套标题+话题`,
        })
        return
      }

      const promises = selectedMaterialsList.map(async (material) => {
        try {
          const draft = materialMetadata[String(material.id)] || {}
          const titlePrompt = String(draft.title || "").trim()
          const tagsPrompt = (draft.tags && draft.tags.length > 0 ? draft.tags.join(" ") : "").trim()
          const filename = String((material as any).filename || "视频素材")
          const baseName = filename.replace(/\.[^.]+$/, "")
          const response = await fetch("/api/v1/ai/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              messages: [{
                role: "user",
                content: `请基于输入的标题/标签 prompt 优化生成短视频标题与标签（中文优先）；若 prompt 为空，则参考文件名进行二创。\n\n输入：\n- 文件名：${filename}\n- 文件名(去扩展)：${baseName}\n- 标题 prompt：${titlePrompt || "（空）"}\n- 标签 prompt：${tagsPrompt || "（空）"}\n\n要求：\n1) title：不超过30字；若有标题 prompt，保留核心含义并润色；如包含英文词请翻译为中文（专有名词可保留原文并加中文释义）\n2) tags：最多4个字符串数组；不要带#；不要重复；尽量沿用/改编标签 prompt 主题\n3) 只返回严格 JSON（不要markdown），格式：{\"title\":\"...\",\"tags\":[\"...\",...]}\n`
              }],
              stream: false
            })
          })
          const data = await response.json()
          if (data.status === "success" && data.content) {
            let cleanContent = data.content.replace(new RegExp("```json", "g"), "").replace(new RegExp("```", "g"), "").trim()
            if (!cleanContent.startsWith("{")) cleanContent = "{" + cleanContent
            if (!cleanContent.endsWith("}")) cleanContent = cleanContent + "}"

            const json = JSON.parse(cleanContent)
            return {
              id: String(material.id),
              metadata: {
                title: json.title,
                tags: normalizeTags(json.tags)
              }
            }
          }
        } catch (e) {
          console.error(`AI generation failed for ${material.filename}`, e)
        }
        return null
      })

      const results = await Promise.all(promises)

      // 更新 plan 的 title (使用第一个生成的结果)
      if (results.length > 0 && results[0]) {
        setPlan(prev => ({
          ...prev,
          title: results[0]!.metadata.title || prev.title,
          tags: results[0]!.metadata.tags || prev.tags
        }))
      }

      setMaterialMetadata(prev => {
        const next = { ...prev }
        results.forEach(res => {
          if (res) {
            next[res.id] = { ...next[res.id], ...res.metadata }
          }
        })
        return next
      })

      toast({ title: "批量生成完成", description: `成功生成 ${results.filter(Boolean).length} 个素材的元数据` })

    } catch (e) {
      toast({ title: "生成出错", description: String(e), variant: "destructive" })
    } finally {
      setIsGeneratingAI(false)
    }
  }

  // 单个素材 AI 生成
  const handleSingleAIGenerate = async (
    materialId: string,
    prompts?: { titlePrompt?: string; tagsPrompt?: string }
  ) => {
    const material = materials.find(m => String(m.id) === materialId)
    if (!material) return

    try {
      const draft = materialMetadata[String(material.id)] || {}
      const titlePrompt = String(prompts?.titlePrompt || draft.title || "").trim()
      const tagsPrompt = String(prompts?.tagsPrompt || (draft.tags && draft.tags.length > 0 ? draft.tags.join(" ") : "") || "").trim()
      const filename = String((material as any).filename || "视频素材")
      const baseName = filename.replace(/\.[^.]+$/, "")
      const response = await fetch("/api/v1/ai/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: [{
            role: "user",
            content: `请基于输入的标题/标签 prompt 优化生成短视频标题与标签（中文优先）；若 prompt 为空，则参考文件名进行二创。\n\n输入：\n- 文件名：${filename}\n- 文件名(去扩展)：${baseName}\n- 标题 prompt：${titlePrompt || "（空）"}\n- 标签 prompt：${tagsPrompt || "（空）"}\n\n要求：\n1) title：不超过30字；若有标题 prompt，保留核心含义并润色；如包含英文词请翻译为中文（专有名词可保留原文并加中文释义）\n2) tags：最多4个字符串数组；不要带#；不要重复；尽量沿用/改编标签 prompt 主题\n3) 只返回严格 JSON（不要markdown），格式：{\"title\":\"...\",\"tags\":[\"...\",...]}\n`
          }],
          stream: false
        })
      })

      const data = await response.json()
      if (data.status === "success" && data.content) {
        let cleanContent = data.content.replace(new RegExp("```json", "g"), "").replace(new RegExp("```", "g"), "").trim()
        if (!cleanContent.startsWith("{")) cleanContent = "{" + cleanContent
        if (!cleanContent.endsWith("}")) cleanContent = cleanContent + "}"

        const json = JSON.parse(cleanContent)

        const nextMetadata = {
          title: json.title,
          tags: normalizeTags(json.tags)
        }
        setMaterialMetadata(prev => ({
          ...prev,
          [materialId]: {
            ...prev[materialId],
            ...nextMetadata
          }
        }))

        toast({ title: "生成成功", description: `已为 ${material.filename} 生成元数据` })
        return nextMetadata
      }
    } catch (e) {
      console.error(`AI generation failed for ${material.filename}`, e)
      toast({ title: "生成失败", description: String(e), variant: "destructive" })
    }
    return null
  }

  // 获取账号显示名称 - 与账号管理页面一致，显示真实用户名
  const getAccountDisplayName = (account: Account) =>
    (account.original_name && account.original_name.trim()) ||
    (account.name && !account.name.startsWith("account_") ? account.name : null) ||
    account.user_id ||
    account.id

  const isDispatchAccount = useCallback((account: Account) => {
    const note = (account.note || "").trim().toLowerCase()
    if (!note) return false
    return note.includes("扫码") || note.includes("scan")
  }, [])

  const platformAccounts = useMemo(() => {
    if (plan.platforms.length === 0) return []
    // 显示所有平台匹配的账号，不再过滤状态
    return accounts.filter((acc) =>
      plan.platforms.includes(acc.platform as PlatformKey)
    )
  }, [plan.platforms, accounts])

  const dispatchAccounts = useMemo(
    () => platformAccounts.filter((acc) => isDispatchAccount(acc)),
    [platformAccounts, isDispatchAccount]
  )

  const internalAccounts = useMemo(
    () => platformAccounts.filter((acc) => !isDispatchAccount(acc)),
    [platformAccounts, isDispatchAccount]
  )

  const filteredAccounts = useMemo(
    () => (accountSource === "dispatch" ? dispatchAccounts : internalAccounts),
    [accountSource, dispatchAccounts, internalAccounts]
  )

  // 账号抽屉内的搜索和分页
  const drawerFilteredAccounts = useMemo(() => {
    if (!accountSearchKeyword.trim()) return filteredAccounts
    const keyword = accountSearchKeyword.toLowerCase()
    return filteredAccounts.filter((acc) => {
      const displayName = getAccountDisplayName(acc).toLowerCase()
      const userId = (acc.user_id || "").toLowerCase()
      return displayName.includes(keyword) || userId.includes(keyword)
    })
  }, [filteredAccounts, accountSearchKeyword])

  const drawerPaginatedAccounts = useMemo(() => {
    const startIndex = (accountDrawerPage - 1) * accountDrawerPerPage
    return drawerFilteredAccounts.slice(startIndex, startIndex + accountDrawerPerPage)
  }, [drawerFilteredAccounts, accountDrawerPage, accountDrawerPerPage])

  const totalDrawerPages = Math.ceil(drawerFilteredAccounts.length / accountDrawerPerPage)

  // 当总页数减少且当前页超过总页数时，自动跳转到最后一页
  useMemo(() => {
    if (accountDrawerPage > totalDrawerPages && totalDrawerPages > 0) {
      setAccountDrawerPage(totalDrawerPages)
    }
  }, [totalDrawerPages, accountDrawerPage])

  // 已选账号的显示（主页面预览区）
  const selectedAccountsList = useMemo(() => {
    return accounts.filter(acc => plan.accounts.includes(acc.id))
  }, [accounts, plan.accounts])

  const selectedMaterialsList = useMemo(() => {
    return materials.filter(m => plan.materials.includes(String(m.id)))
  }, [materials, plan.materials])

  type MaterialPublishPreset = { name: string; platform: string; data: { form?: { title?: string; tags?: string; cover_image?: string } } }
  const [materialPresetSelections, setMaterialPresetSelections] = useState<Record<string, Record<string, string>>>({})
  const presetQuery = useQuery({
    queryKey: ["matrix-material-presets", plan.materials],
    queryFn: async () => {
      const entries = await Promise.all(selectedMaterialsList.map(async material => {
        const response = await fetch(`${backendBaseUrl}/api/v1/files/${material.id}/presets`)
        if (!response.ok) throw new Error("素材预设读取失败")
        const payload = await response.json()
        return [String(material.id), payload.data || {}] as const
      }))
      return Object.fromEntries(entries) as Record<string, Record<string, MaterialPublishPreset>>
    },
    enabled: selectedMaterialsList.length > 0,
    refetchOnWindowFocus: true,
  })

  // 分页数据
  const paginatedMaterials = useMemo(() => {
    const startIndex = (currentPage - 1) * itemsPerPage
    return selectedMaterialsList.slice(startIndex, startIndex + itemsPerPage)
  }, [selectedMaterialsList, currentPage])

  const totalPages = Math.ceil(selectedMaterialsList.length / itemsPerPage)

  // 当总页数减少且当前页超过总页数时，自动跳转到最后一页
  useMemo(() => {
    if (currentPage > totalPages && totalPages > 0) {
      setCurrentPage(totalPages)
    }
  }, [totalPages, currentPage])

  // 切换平台选择
  const togglePlatform = (platform: PlatformKey) => {
    if (initialPlatform) return
    setPlan(prev => ({
      ...prev,
      platforms: prev.platforms.includes(platform)
        ? prev.platforms.filter(p => p !== platform)
        : [...prev.platforms, platform],
      accounts: [], // 切换平台时清空账号选择
    }))
  }

  // 切换账号选择
  const toggleAccount = (accountId: string) => {
    const account = accounts.find(acc => acc.id === accountId)

    if (!account) return

    // 根据 login_status 判断账号是否有效
    const loginStatus = (account as any).login_status || "unknown"
    const platform = account.platform

    // B站特殊处理：无论 login_status 是什么，都默认视为正常（因为使用biliup库）
    let isValidStatus: boolean
    if (platform === "bilibili") {
      isValidStatus = true  // B站账号始终视为有效
    } else {
      isValidStatus = loginStatus === "logged_in"
    }

    // 如果账号登录状态异常，提示用户
    if (!isValidStatus) {
      const statusText = loginStatus === "session_expired" ? "掉线" : "待检测"
      toast({
        title: "账号登录状态异常",
        description: `账号 ${getAccountDisplayName(account)} 的登录状态为"${statusText}"，可能无法正常发布。建议先在账号管理页面重新登录。`,
        variant: "destructive"
      })
      // 仍然允许选择，但给出警告
    }

    setPlan(prev => ({
      ...prev,
      accounts: prev.accounts.includes(accountId)
        ? prev.accounts.filter(id => id !== accountId)
        : [...prev.accounts, accountId],
    }))
  }

  const handlePublishTimingChange = (timing: "immediate" | "scheduled") => {
    if (timing === "immediate") {
      setPlan(prev => ({
        ...prev,
        publishTiming: "immediate",
        scheduleEnabled: false,
        scheduleDate: undefined,
        scheduleTime: undefined,
      }))
      return
    }

    // 选定定时发布时，如果没有设置过时间则默认到最近的整 5 分钟
    const now = new Date()
    const rounded = new Date(now)
    rounded.setMinutes(Math.ceil(now.getMinutes() / 5) * 5 + 5, 0, 0)
    const defaultDate = now.toISOString().split("T")[0]
    const hours = String(rounded.getHours()).padStart(2, "0")
    const minutes = String(rounded.getMinutes()).padStart(2, "0")

    setPlan(prev => ({
      ...prev,
      publishTiming: "scheduled",
      scheduleEnabled: true,
      scheduleDate: prev.scheduleDate || defaultDate,
      scheduleTime: prev.scheduleTime || `${hours}:${minutes}`,
    }))
  }

  const publishMutation = useMutation({
    mutationFn: async () => {
      if (selectedMaterialsList.length === 0) {
        throw new Error("请至少选择一个素材")
      }
      if (plan.accounts.length === 0) {
        throw new Error("请至少选择一个账号")
      }
      if (plan.platforms.length === 0) {
        throw new Error("请选择发布平台")
      }

      // 验证账号平台一致性
      const selectedAccounts = accounts.filter(acc => plan.accounts.includes(acc.id))
      const invalidAccounts = selectedAccounts.filter(
        acc => !plan.platforms.includes(acc.platform as PlatformKey)
      )

      if (invalidAccounts.length > 0) {
        const invalidNames = invalidAccounts.map(acc => getAccountDisplayName(acc)).join(', ')
        toast({
          title: "账号平台不匹配",
          description: `以下账号不属于选中的平台：${invalidNames}`,
          variant: "destructive"
        })
        throw new Error(`账号平台不匹配: ${invalidNames}`)
      }

      // 多平台发布：不指定 platform，让后端自动分组
      const platformCode = plan.platforms.length === 1
        ? PLATFORM_CODE_MAP[plan.platforms[0]]
        : undefined  // 多平台时不指定 platform

      // 构建 items - 使用平台适配器格式化每个素材的元数据
      const items = selectedMaterialsList.map(m => {
        const meta = materialMetadata[m.id]
        // 准备原始元数据
        const rawMetadata = {
          title: meta?.title || plan.title,
          tags: meta?.tags || (plan.tags.length > 0 ? plan.tags : []),
          coverPath: meta?.cover_image || meta?.coverPath || m.cover_image || plan.coverPath || undefined
        }

        // 如果是单平台发布，使用平台适配器格式化
        if (plan.platforms.length === 1) {
          const formatted = PlatformMetadataAdapter.format(plan.platforms[0], rawMetadata)

          return {
            file_id: m.id,
            platform_material_presets: Object.fromEntries(Object.entries(materialPresetSelections[String(m.id)] || {}).filter(([platform]) => plan.platforms.includes(platform as PlatformKey))),
            title: formatted.title || rawMetadata.title,
            description: formatted.combinedContent || "",
            topics: formatted.tags || rawMetadata.tags,
            cover_path: rawMetadata.coverPath
          }
        }

        // 多平台发布时，保留原始格式，让后端根据各自平台处理
        return {
          file_id: m.id,
          platform_material_presets: Object.fromEntries(Object.entries(materialPresetSelections[String(m.id)] || {}).filter(([platform]) => plan.platforms.includes(platform as PlatformKey))),
          title: rawMetadata.title,
          description: "",
          topics: rawMetadata.tags,
          cover_path: rawMetadata.coverPath
        }
      }).filter(item => item.title || item.cover_path || Object.values(item.platform_material_presets || {}).some(Boolean))

      // 构建定时时间
      let scheduledTime = undefined
      if (plan.publishTiming === "scheduled" && plan.scheduleDate && plan.scheduleTime) {
        try {
          const date = new Date(plan.scheduleDate)
          const [hours, minutes] = plan.scheduleTime.split(':')
          date.setHours(parseInt(hours), parseInt(minutes))
          // 格式化为 YYYY-MM-DD HH:MM
          const year = date.getFullYear()
          const month = String(date.getMonth() + 1).padStart(2, '0')
          const day = String(date.getDate()).padStart(2, '0')
          const h = String(date.getHours()).padStart(2, '0')
          const m = String(date.getMinutes()).padStart(2, '0')
          scheduledTime = `${year}-${month}-${day} ${h}:${m}`
        } catch (e) {
          console.error("Date parse error", e)
        }
      }

      // 🆕 NEW: 抖音发布选项 - 仅在包含抖音平台时发送
      const isDouyin = plan.platforms.includes("douyin") && plan.platformConfigEnabled?.douyin === true
      const dSettings = (plan.platformSettings && plan.platformSettings.douyin) || {}

      const payload = {
        file_ids: selectedMaterialsList.map(m => m.id),
        accounts: plan.accounts,
        platform: platformCode,  // 单平台时指定,多平台时为 undefined
        title: plan.title,  // 全局标题,如果为空后端会使用 items 中的信息
        description: "",  // 不再使用描述字段
        topics: plan.tags || [],
        cover_path: plan.coverPath,
        scheduled_time: scheduledTime,
        interval_control_enabled: plan.intervalControlEnabled,
        interval_mode: plan.intervalControlEnabled ? plan.intervalMode : undefined,
        interval_seconds: plan.intervalControlEnabled ? plan.intervalSeconds : undefined,
        random_offset: plan.intervalControlEnabled ? plan.randomOffsetSeconds : undefined,
        priority: 5,
        items: items.length > 0 ? items : undefined,  // items 包含每个素材的润色信息
        // 🆕 NEW: Assignment strategy parameters
        assignment_strategy: plan.assignmentStrategy,
        one_per_account_mode: plan.onePerAccountMode,
        per_platform_overrides: plan.perPlatformOverrides,
        // 🆕 NEW: Deduplication parameters
        allow_duplicate_publish: plan.allowDuplicatePublish,
        dedup_window_days: plan.dedupWindowDays,
        // 🆕 NEW: 每平台专属配置（抖音/快手/小红书/B站/视频号面板，写入 platformSettings）
        platform_settings: withDraftDefault(
          Object.fromEntries(Object.entries(plan.platformSettings || {}).filter(([platform]) => plan.platforms.includes(platform as PlatformKey) && plan.platformConfigEnabled?.[platform as PlatformKey] === true)),
          plan.platforms,
        ),
        // 🆕 NEW: AI 多组标签/话题 — 发布时按账号自动轮转使用素材 ai_tag_groups 的不同组
        use_ai_tag_groups: Boolean(plan.useAiTagGroups),
        // 🆕 NEW: 抖音发布选项 (仅抖音平台)
        ...(isDouyin ? {
          declaration: dSettings.declaration ?? "",
          location: dSettings.poi?.name ?? "",
          random_cover: Boolean(dSettings.useAIRandomCover),
          miniprogram_link: dSettings.miniprogramLink ?? "",
          miniprogram_title: dSettings.miniprogramTitle ?? "",
        } : {}),
      }

      // 调试日志
      console.log('📤 发布 Payload:', JSON.stringify(payload, null, 2))
      console.log('📝 Items 数量:', items.length)
      console.log('📝 Plan Title:', plan.title)
      console.log('📝 Material Metadata:', materialMetadata)

      const response = await fetch("/api/v1/publish/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      })

      if (!response.ok) {
        const error = await response.json()
        throw new Error(error.detail || "发布失败")
      }

      return response.json()
    },
    onSuccess: (response) => {
      const result = response.data || response
      const submitted = Number(result.success_count || 0)
      const failed = Number(result.failed_count || 0)
      const error = result.tasks?.find((task: { status: string; error_message?: string }) => task.status === "failed")?.error_message || result.tasks?.find((task: { status: string; reason?: string }) => task.status === "skipped")?.reason
      toast({
        title: submitted === 0 ? "任务提交失败" : failed > 0 ? "部分任务提交失败" : "任务已提交",
        description: submitted === 0 ? error || "没有任务成功进入发布队列" : `已提交 ${submitted} 条任务${failed > 0 ? `，失败 ${failed} 条：${error || "请检查任务详情"}` : "，发布结果请在任务管理中查看"}`,
        variant: failed > 0 || submitted === 0 ? "destructive" : "default",
      })
    },
    onError: (error: any) => {
      toast({ title: "发布失败", description: error?.message || "请稍后再试", variant: "destructive" })
    },
  })

  // 存草稿 - 保存到投放计划
  const savePlanMutation = useMutation({
    mutationFn: async () => {
      // 1. 先创建投放计划
      const planName = plan.title || `矩阵发布_${new Date().toLocaleDateString()}`
      const planResponse = await fetch(`/api/plans`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: planName,
          platforms: plan.platforms,
          start_date: plan.scheduleDate || new Date().toISOString().split('T')[0],
          end_date: plan.scheduleDate || new Date().toISOString().split('T')[0],
          goal_type: "matrix_publish",
          remark: plan.tags.join(' ') || "",
          created_by: "matrix_publish"
        }),
      })
      if (!planResponse.ok) throw new Error("创建投放计划失败")
      const planResult = await planResponse.json()
      const planId = planResult.data?.result?.plan_id

      if (!planId) throw new Error("获取计划ID失败")

      const dispatchMode = plan.intervalMode === "video_first" ? "fixed" : "random"
      const now = new Date()
      const today = now.toISOString().split("T")[0]
      const currentTime = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`
      const timeStrategy = plan.publishTiming === "scheduled" && plan.scheduleDate
        ? {
          mode: "once",
          date: plan.scheduleDate,
          time_points: plan.scheduleTime ? [plan.scheduleTime] : []
        }
        : {
          mode: "once",
          date: today,
          time_points: [currentTime]
        }

      // 2. 为每个平台创建任务包
      for (const platform of plan.platforms) {
        const platformAccounts = plan.accounts.filter(accId => {
          const acc = accounts.find(a => a.id === accId)
          return acc && acc.platform === platform
        })

        if (platformAccounts.length === 0) continue

        await fetch(`/api/task-packages`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            plan_id: planId,
            name: `${planName}_${platform}`,
            platform: platform,
            account_ids: platformAccounts,
            material_ids: plan.materials,
            dispatch_mode: dispatchMode,
            time_strategy: timeStrategy,
            created_by: "matrix_publish"
          }),
        })
      }

      return { success: true, plan_id: planId }
    },
    onSuccess: (result) => {
      toast({ title: "保存成功", description: `草稿已保存到投放计划 (ID: ${result.plan_id})` })
      queryClient.invalidateQueries({ queryKey: ["plans"] })
    },
    onError: (error: any) => {
      toast({ title: "保存失败", description: error?.message || "请稍后再试", variant: "destructive" })
    },
  })

  // 渲染平台配置组件
  const renderPlatformConfig = (platform: PlatformKey) => {
    const commonProps = {
      data: plan,
      onChange: (newData: any) => setPlan(prev => ({ ...prev, ...newData }))
    }

    const titles: Partial<Record<PlatformKey, string>> = {
      douyin: "抖音配置",
      kuaishou: "快手配置",
      xiaohongshu: "小红书配置",
      bilibili: "B站配置",
      channels: "视频号配置",
      twitter: "推特配置",
    }
    let config: ReactNode = null
    switch (platform) {
      case "douyin": config = <DouyinConfig key="douyin" {...commonProps} />; break
      case "kuaishou": config = <KuaishouConfig key="kuaishou" {...commonProps} />; break
      case "xiaohongshu": config = <XhsConfig key="xhs" {...commonProps} />; break
      case "bilibili": config = <BilibiliConfig key="bilibili" {...commonProps} />; break
      case "channels": config = <VideoChannelConfig key="channels" {...commonProps} />; break
      case "twitter": config = <TwitterConfig key="twitter" {...commonProps} />; break
      // TikTok and YouTube both use the shared metadata editor. Their server-side
      // adapters add platform-specific fields such as visibility / playlist.
      case "tiktok":
      case "youtube": return null
      default: return null
    }
    return (
      <div key={`config-${platform}`} className="min-w-0">
        <div className="flex items-center justify-between border border-border/70 bg-black px-4 py-3 text-sm text-foreground">
          <Label htmlFor={`platform-config-${platform}`}>{titles[platform] || platform}</Label>
          <Switch id={`platform-config-${platform}`} checked={plan.platformConfigEnabled?.[platform] === true} onCheckedChange={(enabled) => setPlan(prev => ({ ...prev, platformConfigEnabled: { ...prev.platformConfigEnabled, [platform]: enabled } }))} />
        </div>
        {plan.platformConfigEnabled?.[platform] === true && <div className="pt-2">{config}</div>}
      </div>
    )
  }

  return (
    <div className="space-y-8 px-4 py-4 md:px-6 md:py-6">
      {initialPlatform && <PublishBreadcrumb platform={PLATFORMS.find(p => p.key === initialPlatform)?.name || initialPlatform} mode="video" />}
      <PageHeader
        icon={initialPlatform ? <Image src={PLATFORMS.find(p => p.key === initialPlatform)?.icon || "/x.svg"} alt={PLATFORMS.find(p => p.key === initialPlatform)?.name || initialPlatform} width={32} height={32} className="h-8 w-8 object-contain" /> : undefined}
        title={initialPlatform ? `${PLATFORMS.find(p => p.key === initialPlatform)?.name}视频发布` : "矩阵发布"}
        description={initialPlatform ? "仅使用当前平台的账号、素材预设和发布配置" : undefined}
        // description="一键分发内容到多个平台，支持定时、变量、间隔控制"
        actions={
          <div className="flex gap-3">
            {/* <Button
              variant="outline"
              onClick={() => savePlanMutation.mutate()}
              disabled={savePlanMutation.isPending || plan.platforms.length === 0}
              className="border-border/70 bg-black hover:bg-accent/50 text-foreground"
            >
              {savePlanMutation.isPending ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Save className="mr-2 h-4 w-4" />
              )}
              存草稿
            </Button> */}
            <Button
              onClick={() => publishMutation.mutate()}
              disabled={publishMutation.isPending || plan.platforms.length === 0}
              className="border-border/70 bg-black hover:bg-accent/50 text-foreground"
            >
              {publishMutation.isPending ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Send className="mr-2 h-4 w-4" />
              )}
              提交所选任务
            </Button>
          </div>
        }
      />

      <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_380px] items-start gap-6">
        <div className="space-y-5 min-w-0">

      {/* 1. 平台选择 */}
      {!initialPlatform && <div className="space-y-4">
        <Label className="text-base font-medium">发布渠道</Label>
        <div className="rounded-2xl border border-border/70 bg-card p-5">
          <PlatformSelector
            selected={plan.platforms}
            onSelect={togglePlatform}
          />
        </div>
      </div>}

      {/* 各平台专属配置：为每个已选平台渲染独立配置面板 */}
      {plan.platforms.length > 0 && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <Label className="text-base font-medium">平台专属配置</Label>
            <span className="text-[11px] text-foreground/40">已选 {plan.platforms.length} 个平台</span>
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {plan.platforms.map((platform) => {
              const configNode = renderPlatformConfig(platform)
              if (!configNode) return null
              return <div key={platform} className="min-w-0">{configNode}</div>
            })}
          </div>
        </div>
      )}

      {/* 2. 通用内容配置 */}
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <Label className="text-base font-medium">{initialPlatform ? `${PLATFORMS.find(p => p.key === initialPlatform)?.name}内容编辑` : "内容编辑"}</Label>
          <Button
            variant="outline"
            size="sm"
            className="h-8 border-border/70 bg-black hover:bg-accent/50 text-foreground"
            onClick={() => setMaterialPickerOpen(true)}
          >
            <Plus className="w-3 h-3 mr-2" />
            添加素材
          </Button>
        </div>

        <div className="rounded-2xl border border-border/70 bg-card p-6 space-y-6">
          {/* 素材列表 - 分页列表形式 */}
          {selectedMaterialsList.length > 0 ? (
            <div className="space-y-3">
              {paginatedMaterials.map((m, index) => {
                const globalIndex = (currentPage - 1) * itemsPerPage + index
                const metadata = materialMetadata[m.id]
                const hasMetadata = metadata && (metadata.title || (metadata.tags && metadata.tags.length > 0) || metadata.cover_image || metadata.coverPath)

                return (
                  <div
                    key={m.id}
                    className="flex items-start gap-4 p-4 rounded-xl border border-border/70 bg-card/20 hover:bg-card/30 transition-all group"
                  >
                    {/* 序号 */}
                    <div className="flex-shrink-0 w-8 h-8 rounded-full bg-black flex items-center justify-center text-xs text-muted-foreground font-medium">
                      {globalIndex + 1}
                    </div>

                    {/* 首帧预览（不叠加 AI 封面） */}
                    <div className="relative w-24 h-32 rounded-lg overflow-hidden border border-border/70 shrink-0 bg-black">
                      {(() => {
                        const firstFrame = firstFrameById[String(m.id)]
                        if (firstFrame) {
                          return <Image src={toBackendFileUrl(firstFrame)} alt={m.title || m.filename} fill className="object-cover" unoptimized />
                        }
                        return (
                          <div className="w-full h-full flex items-center justify-center">
                            <Video className="w-6 h-6 text-foreground/20" />
                          </div>
                        )
                      })()}
                      {/* 元数据指示器 */}
                      {hasMetadata && (
                        <div className="absolute top-1 right-1 bg-gradient-to-r from-white to-white rounded-full p-0.5">
                          <Sparkles className="w-2.5 h-2.5 text-foreground" />
                        </div>
                      )}
                    </div>

                    {/* 信息和元数据 */}
                    <div className="flex-1 min-w-0 space-y-3">
                      {/* 文件名 */}
                      <div>
                        <p className="text-sm font-medium text-foreground truncate">{m.filename}</p>
                        <p className="text-xs text-foreground/40 mt-0.5">
                          ID: {m.id} · {formatSizeMb((m as any).filesize)}MB · 时长: {formatDuration((m as any).duration)}
                        </p>
                      </div>

                      <div className="grid gap-2 sm:grid-cols-2">
                        {plan.platforms.map(platform => {
                          const platformKey = platform === "channels" ? "wechat" : platform
                          const available = Object.entries(presetQuery.data?.[String(m.id)] || {}).filter(([, preset]) => preset.platform === "all" || preset.platform === platformKey)
                          const selectedId = materialPresetSelections[String(m.id)]?.[platform] || "default"
                          const selected = presetQuery.data?.[String(m.id)]?.[selectedId]
                          return <div key={platform} className="space-y-1">
                            <Label className="text-xs text-zinc-400">{PLATFORMS.find(p => p.key === platform)?.name} · 素材预设</Label>
                            <Select value={selectedId} disabled={presetQuery.isPending || presetQuery.isError} onValueChange={value => setMaterialPresetSelections(prev => ({ ...prev, [String(m.id)]: { ...prev[String(m.id)], [platform]: value === "default" ? "" : value } }))}>
                              <SelectTrigger className="border-zinc-700"><SelectValue /></SelectTrigger>
                              <SelectContent className="border-zinc-700"><SelectItem value="default">通用配置 / 当前编辑内容</SelectItem>{available.map(([id, preset]) => <SelectItem key={id} value={id}>{preset.name}</SelectItem>)}</SelectContent>
                            </Select>
                            {selected && <p className="text-xs text-zinc-400 truncate" title={selected.data.form?.title}>{selected.data.form?.title || "无标题"} · {selected.data.form?.tags || "无标签"} · {selected.data.form?.cover_image ? "有封面" : "无封面"}</p>}
                          </div>
                        })}
                        {presetQuery.isError && <Button size="sm" variant="secondary" onClick={() => void presetQuery.refetch()}>预设加载失败，点击重试</Button>}
                      </div>

                      {/* 通用配置预览；平台发布使用上方选择的素材预设。 */}
                      <div className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant="secondary" className="border border-zinc-700 bg-zinc-900 text-zinc-300">通用配置</Badge>
                          <span className="text-xs text-zinc-500">下方展示通用内容；各平台使用上方所选预设，未选择预设时使用通用配置。</span>
                        </div>
                      {hasMetadata ? (
                        <div className="space-y-2">
                          {metadata.title && (
                            <div className="flex items-start gap-2">
                              <span className="text-xs text-foreground/40 shrink-0 min-w-[40px]">标题:</span>
                              <p className="text-xs text-foreground/80 line-clamp-1">{String(metadata.title)}</p>
                            </div>
                          )}
                          {metadata.tags && metadata.tags.length > 0 && (
                            <div className="flex items-start gap-2">
                              <span className="text-xs text-foreground/40 shrink-0 min-w-[40px]">标签:</span>
                              <div className="flex flex-wrap gap-1">
                                {metadata.tags.map((tag, i) => (
                                  <Badge key={i} variant="secondary" className="text-[10px] h-5 px-1.5">
                                    #{tag}
                                  </Badge>
                                ))}
                              </div>
                            </div>
                          )}
                          {(metadata.cover_image || metadata.coverPath) && (
                            <div className="flex items-start gap-2">
                              <span className="text-xs text-foreground/40 shrink-0 min-w-[40px]">封面:</span>
                              <div className="relative w-16 h-20 rounded border border-border/70 overflow-hidden">
                                <Image src={toBackendFileUrl(metadata.cover_image || metadata.coverPath || "")} alt="封面" fill className="object-cover" unoptimized />
                              </div>
                            </div>
                          )}
                        </div>
                      ) : (
                        <p className="text-xs text-foreground/30 italic">未配置通用内容，点击编辑按钮添加</p>
                      )}
                      </div>
                    </div>

                    {/* 操作按钮 */}
                    <div className="flex flex-col gap-2 shrink-0">
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-8 border-border/70 hover:bg-accent/50"
                        onClick={() => setEditingMaterialId(String(m.id))}
                      >
                        <Edit2 className="w-3 h-3 mr-1.5" />
                        编辑
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-8 text-white hover:bg-black hover:text-white"
                        onClick={() => setPlan(prev => ({ ...prev, materials: prev.materials.filter(id => id !== String(m.id)) }))}
                      >
                        <Trash2 className="w-3 h-3 mr-1.5" />
                        删除
                      </Button>
                    </div>
                  </div>
                )
              })}

              {/* 分页控件 */}
              <Pagination
                page={currentPage}
                pageCount={Math.max(1, totalPages)}
                total={selectedMaterialsList.length}
                onPageChange={(p) => setCurrentPage(p)}
                className="py-2 border-t border-border/70"
              />

              {/* 批量操作提示 */}
              <div className="flex items-center justify-between pt-3 border-t border-border/70">
                <div className="flex items-center gap-2 text-xs text-foreground/40">
                  <Sparkles className="w-3 h-3" />
                  <span>共 {selectedMaterialsList.length} 个素材</span>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 text-xs border-border text-white hover:bg-black"
                  onClick={handleBatchAIGenerate}
                  disabled={isGeneratingAI}
                >
                  <Sparkles className={cn("w-3 h-3 mr-1.5", isGeneratingAI && "animate-spin")} />
                  {isGeneratingAI ? "批量生成中..." : "批量AI生成"}
                </Button>
              </div>
            </div>
          ) : (
            <div
              className="border-2 border-dashed border-border/70 rounded-xl h-32 flex flex-col items-center justify-center text-foreground/40 cursor-pointer hover:border-border/80 hover:bg-accent/40 transition-all"
              onClick={() => setMaterialPickerOpen(true)}
            >
              <Plus className="w-6 h-6 mb-2" />
              <span>点击添加视频素材</span>
            </div>
          )}

        </div>
      </div>

        </div>

        <div className="space-y-5 min-w-0">

      {/* 4. 账号选择 */}
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <Label className="text-base font-medium">选择账号</Label>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              className="h-8 border-border/70 bg-black hover:bg-accent/50 text-foreground"
              onClick={() => setAccountDrawerOpen(true)}
            >
              <Plus className="w-3 h-3 mr-2" />
              {initialPlatform ? "更多选择" : "选择账号"}
            </Button>
          </div>
        </div>

        <div className="rounded-2xl border border-border/70 bg-card p-5">
          {initialPlatform ? <><p className="text-xs text-muted-foreground">{accountsLoading ? "正在加载账号..." : accountsError ? "账号加载失败，请检查账号服务后刷新页面" : ""}</p><PlatformAccountPicker accounts={platformAccounts} selected={plan.accounts} onChange={ids => setPlan(prev => ({ ...prev, accounts: ids }))} /></> : plan.platforms.length > 0 ? (
            selectedAccountsList.length > 0 ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between pb-2 border-b border-border/70">
                  <div className="text-xs text-muted-foreground">
                    已选 {selectedAccountsList.length} 个账号
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 text-xs text-white hover:text-white hover:bg-black"
                    onClick={() => setPlan(prev => ({ ...prev, accounts: [] }))}
                  >
                    清空
                  </Button>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
                  {selectedAccountsList.map(account => {
                    const displayName = getAccountDisplayName(account)
                    return (
                      <div
                        key={account.id}
                        className="flex items-center gap-3 p-3 rounded-xl border border-primary/50 bg-black relative group"
                      >
                        <div className="relative w-10 h-10 shrink-0">
                          <div className="w-10 h-10 rounded-full bg-black flex items-center justify-center border border-border/70 overflow-hidden">
                            {account.avatar ? (
                              <img
                                src={account.avatar}
                                alt={displayName || "Avatar"}
                                className="object-cover w-full h-full"
                                referrerPolicy="no-referrer"
                              />
                            ) : (
                              <span className="text-sm font-medium">{(displayName || "U").slice(0, 1)}</span>
                            )}
                          </div>
                          <div className="absolute -bottom-1 -right-1 w-5 h-5 rounded-full bg-black border border-border/70 flex items-center justify-center p-0.5">
                            <Image
                              src={PLATFORMS.find(p => p.key === (account.platform as any))?.icon ?? "/Tiktok.svg"}
                              alt={account.platform ?? "平台"}
                              width={16}
                              height={16}
                              className="object-contain"
                            />
                          </div>
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="text-sm font-medium truncate text-primary">
                            {displayName}
                          </div>
                          <div className="text-[10px] text-muted-foreground truncate">
                            ID: {account.user_id || "未知"}
                          </div>
                        </div>
                        <button
                          onClick={() => toggleAccount(account.id)}
                          className="absolute top-2 right-2 opacity-0 group-hover:opacity-100 transition-opacity"
                        >
                          <X className="w-3.5 h-3.5 text-muted-foreground hover:text-white" />
                        </button>
                      </div>
                    )
                  })}
                </div>
              </div>
            ) : (
              <div
                className="border-2 border-dashed border-border/70 rounded-xl h-32 flex flex-col items-center justify-center text-foreground/40 cursor-pointer hover:border-border/80 hover:bg-accent/40 transition-all"
                onClick={() => setAccountDrawerOpen(true)}
              >
                <Plus className="w-6 h-6 mb-2" />
                <span>点击选择发布账号</span>
              </div>
            )
          ) : (
            <div className="py-12 text-center text-foreground/40 text-sm border-2 border-dashed border-border/70 rounded-xl">
              请先选择发布平台
            </div>
          )}
        </div>
      </div>

      {/* 🆕 NEW: 4.5 任务分配策略 */}
      {plan.accounts.length > 0 && plan.materials.length > 0 && (
        <AssignmentStrategySelector
          config={{
            assignmentStrategy: plan.assignmentStrategy,
            onePerAccountMode: plan.onePerAccountMode,
            perPlatformOverrides: plan.perPlatformOverrides,
            allowDuplicatePublish: plan.allowDuplicatePublish,
            dedupWindowDays: plan.dedupWindowDays
          }}
          onChange={(config) => setPlan({ ...plan, ...config })}
          videoCount={plan.materials.length}
          accountCount={plan.accounts.length}
        />
      )}

        </div>
      </div>

      {/* 5. 发布设置 */}
      <div className="space-y-4">
        <Label className="text-base font-medium">发布设置</Label>
        <div className="rounded-2xl border border-border/70 bg-card p-6 space-y-8">
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <Label className="text-foreground/70">发布时间</Label>
                <Badge variant="outline" className="rounded-full border-border/80 bg-black text-[11px] text-foreground/70">
                  必选
                </Badge>
              </div>
              <div className="text-xs text-muted-foreground">
                {plan.publishTiming === "immediate" ? "提交后立即触发" : "按设定时间自动发布"}
              </div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => handlePublishTimingChange("immediate")}
                className={cn(
                  "group rounded-2xl border p-4 text-left transition-all",
                  plan.publishTiming === "immediate"
                    ? "border-primary/50 bg-black shadow-[0_0_0_1px_rgba(94,234,212,0.2)]"
                    : "border-border/70 bg-black hover:border-border/80"
                )}
              >
                <div className="flex items-center gap-3">
                  <span
                    className={cn(
                      "h-4 w-4 rounded-full border",
                      plan.publishTiming === "immediate"
                        ? "border-primary bg-primary/70"
                        : "border-border"
                    )}
                  />
                  <div>
                    <div className="font-medium">立即发布</div>
                    <div className="text-xs text-muted-foreground mt-1">快速发出，适合实时热点</div>
                  </div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => handlePublishTimingChange("scheduled")}
                className={cn(
                  "group rounded-2xl border p-4 text-left transition-all",
                  plan.publishTiming === "scheduled"
                    ? "border-primary/50 bg-black shadow-[0_0_0_1px_rgba(94,234,212,0.2)]"
                    : "border-border/70 bg-card hover:border-border/80"
                )}
              >
                <div className="flex items-center gap-3">
                  <span
                    className={cn(
                      "h-4 w-4 rounded-full border",
                      plan.publishTiming === "scheduled"
                        ? "border-primary bg-primary/70"
                        : "border-border"
                    )}
                  />
                  <div className="flex flex-col gap-1">
                    <div className="font-medium">定时发布</div>
                    <div className="text-xs text-muted-foreground">设置时间自动发，适合批量排期</div>
                    {plan.scheduleDate && plan.scheduleTime && (
                      <div className="text-[11px] text-primary/90">
                        已设置：{plan.scheduleDate} {plan.scheduleTime}
                      </div>
                    )}
                  </div>
                </div>
              </button>
            </div>

            {plan.publishTiming === "scheduled" && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 animate-in fade-in slide-in-from-top-2">
                <div className="space-y-2">
                  <Label className="text-xs text-muted-foreground">日期</Label>
                  <DatePicker
                    value={plan.scheduleDate}
                    onChange={(date) => setPlan(prev => ({ ...prev, scheduleDate: date }))}
                    placeholder="选择日期"
                    className="w-full"
                  />
                </div>
                <div className="space-y-2">
                  <Label className="text-xs text-muted-foreground">时间</Label>
                  <TimePicker
                    value={plan.scheduleTime}
                    onChange={(time) => setPlan(prev => ({ ...prev, scheduleTime: time }))}
                    className="w-full"
                  />
                </div>
              </div>
            )}
          </div>

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <Label className="text-foreground/70">间隔方式</Label>
                <Badge variant="outline" className="rounded-full border-border/80 bg-black text-[11px] text-foreground/70">
                  矩阵节奏
                </Badge>
              </div>
              <div className="flex items-center gap-3">
                <div className="text-xs text-muted-foreground hidden md:block">
                  {plan.intervalControlEnabled ? "选择账号与视频的排布方式" : "关闭状态：默认同时发布"}
                </div>
                <div className="flex items-center gap-2 rounded-full border border-border/70 bg-card/40 px-3 py-1.5">
                  <span className="text-xs text-foreground/70">发布间隔控制</span>
                  <Switch
                    checked={plan.intervalControlEnabled}
                    onCheckedChange={(checked) => setPlan((prev) => ({ ...prev, intervalControlEnabled: checked }))}
                    className="scale-90"
                  />
                </div>
              </div>
            </div>
            {plan.intervalControlEnabled ? (
              <>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {INTERVAL_OPTIONS.map((option) => {
                  const active = plan.intervalMode === option.key
                  return (
                    <button
                      key={option.key}
                      type="button"
                      onClick={() => setPlan(prev => ({ ...prev, intervalMode: option.key }))}
                      className={cn(
                        "group rounded-2xl border p-4 text-left transition-all",
                        active
                          ? "border-primary/50 bg-black shadow-[0_0_0_1px_rgba(94,234,212,0.2)]"
                          : "border-border/70 bg-card hover:border-border/80"
                      )}
                    >
                      <div className="flex items-start gap-3 mb-3">
                        <span
                          className={cn(
                            "mt-1 h-4 w-4 rounded-full border",
                            active ? "border-primary bg-primary/70" : "border-border"
                          )}
                        />
                        <div className="space-y-1">
                          <div className="font-medium">{option.title}</div>
                          <div className="text-xs text-muted-foreground leading-relaxed">{option.description}</div>
                        </div>
                      </div>

                      <div className="rounded-xl border border-border/40 bg-card/20 p-3 space-y-2">
                        <div className="grid grid-cols-[60px_repeat(3,minmax(0,1fr))] gap-2 text-[11px] text-muted-foreground">
                          <div />
                          {PREVIEW_ACCOUNTS.map((name, idx) => (
                            <div key={`${option.key}-account-${idx}`} className="text-center font-medium">
                              {name}
                            </div>
                          ))}
                        </div>
                        <div className="space-y-2">
                          {option.preview.map((row, rowIdx) => (
                            <div
                              key={`${option.key}-row-${rowIdx}`}
                              className="grid grid-cols-[60px_repeat(3,minmax(0,1fr))] gap-2 items-center"
                            >
                              <div className="text-right text-xs text-muted-foreground">{row.time}</div>
                              {row.slots.map((slot, slotIdx) => (
                                <div
                                  key={`${option.key}-slot-${rowIdx}-${slotIdx}`}
                                  className={cn(
                                    "flex h-8 items-center justify-center rounded-lg border border-dashed border-border/70 bg-black text-[11px]",
                                    slot && `${PREVIEW_COLORS[slotIdx % PREVIEW_COLORS.length]} border-solid font-medium`
                                  )}
                                >
                                  {slot && <span>{slot}</span>}
                                </div>
                              ))}
                            </div>
                          ))}
                        </div>
                      </div>
                    </button>
                  )
                })}
              </div>

              {/* 🆕 发布间隔时长 + 随机偏移 */}
              <div className="mt-3 flex flex-wrap items-end gap-5 rounded-xl border border-border/60 bg-card/20 px-4 py-3">
                <div className="space-y-1.5">
                  <Label className="text-xs text-foreground/60">间隔时长（秒）</Label>
                  <div className="flex items-center gap-2">
                    <Input
                      type="number"
                      min={10}
                      step={10}
                      value={plan.intervalSeconds}
                      onChange={(e) =>
                        setPlan(prev => ({
                          ...prev,
                          intervalSeconds: Math.max(10, parseInt(e.target.value) || 300)
                        }))
                      }
                      className="w-28 h-9 text-sm"
                    />
                    <span className="text-xs text-muted-foreground">秒（≥10）</span>
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs text-foreground/60">相邻批次间隔浮动（±秒）</Label>
                  <div className="flex items-center gap-2">
                    <Input
                      type="number"
                      min={0}
                      step={10}
                      value={plan.randomOffsetSeconds}
                      onChange={(e) =>
                        setPlan(prev => ({
                          ...prev,
                          randomOffsetSeconds: Math.max(0, parseInt(e.target.value) || 0)
                        }))
                      }
                      className="w-28 h-9 text-sm"
                    />
                    <span className="text-xs text-muted-foreground">0=固定间隔</span>
                  </div>
                </div>
              </div>
              </>
            ) : (
              <div className="rounded-xl border border-border/70 bg-card/20 px-4 py-3 text-xs text-muted-foreground">
                未开启间隔控制：将按高并发提交任务（同时发布）。如需节奏控制，请开启开关并选择一种排布方式。
              </div>
            )}

            {/* 🆕 NEW: 间隔时间轴预览 */}
            {plan.intervalControlEnabled && (
              <div className="mt-4">
                <IntervalTimelinePreview
                  startTime={plan.publishTiming === "scheduled" && plan.scheduleDate && plan.scheduleTime ? `${plan.scheduleDate.slice(0, 10)}T${plan.scheduleTime}:00+08:00` : undefined}
                  mode={plan.intervalMode}
                  intervalSeconds={plan.intervalSeconds}
                  randomOffset={plan.randomOffsetSeconds}
                  videoCount={plan.materials.length}
                  accountCount={plan.accounts.length}
                />
              </div>
            )}
          </div>

          {/* 🆕 AI 多组标签/话题：同一视频生成多套差异化标题+话题，发布时按账号轮转分发 */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <Label className="text-foreground/70">AI 标签/话题</Label>
                <Badge variant="outline" className="rounded-full border-border/80 bg-black text-[11px] text-foreground/70">
                  多组分发
                </Badge>
              </div>
              <div className="flex items-center gap-2 rounded-full border border-border/70 bg-card/40 px-3 py-1.5">
                <span className="text-xs text-foreground/70">启用多组</span>
                <Switch
                  checked={plan.aiGroupCount > 1}
                  onCheckedChange={(checked) =>
                    setPlan(prev => ({
                      ...prev,
                      aiGroupCount: checked ? 3 : 1,
                      ...(checked ? {} : { useAiTagGroups: false }),
                    }))
                  }
                  className="scale-90"
                />
              </div>
            </div>

            {plan.aiGroupCount > 1 ? (
              <div className="rounded-xl border border-border/60 bg-card/20 px-4 py-3 space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div className="space-y-1.5">
                    <Label className="text-xs text-foreground/60">每组数量</Label>
                    <div className="flex items-center gap-2">
                      <Input
                        type="number"
                        min={2}
                        max={5}
                        value={plan.aiGroupCount}
                        onChange={(e) => {
                          const v = Math.min(5, Math.max(2, parseInt(e.target.value) || 3))
                          setPlan(prev => ({ ...prev, aiGroupCount: v }))
                        }}
                        className="w-20 h-9 text-sm"
                      />
                      <span className="text-xs text-muted-foreground">组（每组独立 标题+话题）</span>
                    </div>
                  </div>
                  <div className="flex items-end pb-1">
                    <div className="flex items-center gap-2 rounded-full border border-border/70 bg-black px-3 py-1.5">
                      <span className="text-xs text-foreground/70">只换话题（标题复用第1组）</span>
                      <Switch
                        checked={plan.tagsOnlyGroups}
                        onCheckedChange={(checked) => setPlan(prev => ({ ...prev, tagsOnlyGroups: checked }))}
                        className="scale-90"
                      />
                    </div>
                  </div>
                </div>

                <div className="rounded-lg border border-border/40 bg-black/40 px-3 py-2.5 flex items-center justify-between">
                  <div className="space-y-0.5">
                    <div className="text-xs text-foreground/80">发布时自动轮转不同组</div>
                    <div className="text-[11px] text-muted-foreground">
                      同一视频发给多个账号时，账号按顺序使用第 1/2/3… 组标题+话题，实现一稿多话题分发
                    </div>
                  </div>
                  <Switch
                    checked={plan.useAiTagGroups}
                    onCheckedChange={(checked) => setPlan(prev => ({ ...prev, useAiTagGroups: checked }))}
                  />
                </div>

                <div className="text-[11px] text-muted-foreground leading-relaxed">
                  点击「批量AI生成」即为每个素材生成 {plan.aiGroupCount} 组差异化标题+话题并持久化到素材。
                  发布时建议配合「发布间隔控制」使用，避免同一账号短时间内发布多条雷同内容。
                </div>
              </div>
            ) : (
              <div className="rounded-xl border border-border/70 bg-card/20 px-4 py-3 text-xs text-muted-foreground">
                单组模式：每个素材只生成一套标题+话题（默认）。
                开启「多组分发」后，可为同一视频生成多套差异化话题，发布到不同账号时自动轮转使用。
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Material Picker Dialog */}
      <Dialog open={materialPickerOpen} onOpenChange={setMaterialPickerOpen}>
        <DialogContent className="max-w-3xl bg-black border-border/70 text-foreground">
          <DialogHeader>
            <DialogTitle>选择素材</DialogTitle>
          </DialogHeader>
          <div className="flex items-center gap-2 mb-4">
            <Search className="w-4 h-4 text-muted-foreground" />
            <Input
              placeholder="搜索素材..."
              className="bg-card/20 border-border/70"
              value={materialKeyword}
              onChange={(e) => setMaterialKeyword(e.target.value)}
            />
          </div>
          <ScrollArea className="h-[400px]">
            <div className="grid grid-cols-4 gap-4">
              {materials
                .filter(m => m.filename.toLowerCase().includes(materialKeyword.toLowerCase()))
                .map(m => {
                  const isSelected = plan.materials.includes(String(m.id))
                  return (
                    <div
                      key={m.id}
                      className={cn(
                        "relative aspect-[3/4] rounded-lg overflow-hidden border cursor-pointer transition-all group",
                        isSelected ? "border-border ring-2 ring-black/50" : "border-border/70 hover:border-border"
                      )}
                      onClick={() => {
                        setPlan(prev => ({
                          ...prev,
                          materials: isSelected
                            ? prev.materials.filter(id => id !== String(m.id))
                            : [...prev.materials, String(m.id)]
                        }))
                      }}
                    >
                      {(() => {
                        const firstFrame = firstFrameById[String(m.id)]
                        if (firstFrame) {
                          return <Image src={toBackendFileUrl(firstFrame)} alt={m.title || "Material"} fill className="object-cover" unoptimized />
                        }
                        return (
                          <div className="w-full h-full bg-black flex items-center justify-center">
                            <Video className="w-8 h-8 text-foreground/20" />
                          </div>
                        )
                      })()}
                      <div className="absolute inset-x-0 bottom-0 p-2 bg-gradient-to-t from-black/80 to-transparent">
                        <p className="text-xs text-foreground truncate">{m.filename}</p>
                      </div>
                      {isSelected && (
                        <div className="absolute top-2 right-2 bg-card text-foreground rounded-full p-1">
                          <Check className="w-3 h-3" />
                        </div>
                      )}
                    </div>
                  )
                })}
            </div>
          </ScrollArea>
          <DialogFooter>
            <Button onClick={() => setMaterialPickerOpen(false)}>完成</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Material Metadata Editor */}
      {
        editingMaterialId && (() => {
          const material = materials.find(m => String(m.id) === editingMaterialId)
          if (!material) return null

          return (
            <MaterialMetadataEditor
              material={{
                ...material,
                title: material.title || material.filename,
                cover_image: material.cover_image || undefined
              }}
              metadata={materialMetadata[editingMaterialId] || {}}
              selectedPlatforms={plan.platforms}  // 传递选中的平台
              onSave={async (metadata) => {
                // 更新本地状态
                setMaterialMetadata(prev => ({
                  ...prev,
                  [editingMaterialId]: metadata
                }))

                // 保存到后端数据库（与“素材管理”同一张表字段，保证互通）
                try {
                  const payload: Record<string, any> = {}
                  if ("title" in metadata) payload.title = metadata.title
                  if ("description" in metadata) payload.description = metadata.description
                  if ("tags" in metadata) payload.tags = (metadata.tags || []).join(" ")
                  if ("cover_image" in metadata || "coverPath" in metadata) {
                    payload.cover_image = metadata.cover_image ?? metadata.coverPath ?? null
                  }

                  const response = await fetch(`/api/files/${editingMaterialId}`, {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload)
                  })

                  const data = await response.json()

                  if (data.success === false) {
                    throw new Error(data.message || "保存失败")
                  }

                  queryClient.invalidateQueries({ queryKey: ["materials"] })

                  toast({
                    title: "保存成功",
                    description: "素材元数据已保存到数据库"
                  })
                } catch (error: any) {
                  console.error("Failed to save metadata:", error)
                  toast({
                    title: "保存失败",
                    description: error.message,
                    variant: "destructive"
                  })
                }
              }}
              onClose={() => setEditingMaterialId(null)}
              onAIGenerate={handleSingleAIGenerate}
            />
          )
        })()}

      {/* Account Selection Drawer */}
      <Sheet open={accountDrawerOpen} onOpenChange={setAccountDrawerOpen}>
        <SheetContent
          side="right"
          className="w-[95vw] sm:w-[85vw] lg:w-[75vw] xl:w-[1000px] sm:max-w-none bg-black border-border/70 text-foreground overflow-y-auto"
        >
          <SheetHeader>
            <SheetTitle className="text-foreground">选择账号</SheetTitle>
            <SheetDescription className="text-muted-foreground">
              从 {filteredAccounts.length} 个可用账号中选择发布账号
            </SheetDescription>
          </SheetHeader>

          <div className="mt-6 space-y-4">
            {/* 账号来源切换和搜索 */}
            <div className="flex items-center gap-3">
              <div className="flex-1 relative">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-foreground/40" />
                <Input
                  placeholder="搜索账号名称或ID..."
                  className="pl-9 bg-card/20 border-border/70 text-foreground placeholder:text-foreground/40"
                  value={accountSearchKeyword}
                  onChange={(e) => {
                    setAccountSearchKeyword(e.target.value)
                    setAccountDrawerPage(1)
                  }}
                />
              </div>
            </div>

            {/* 已选账号统计 */}
            <div className="flex items-center justify-between px-3 py-2 rounded-lg bg-black border border-primary/20">
              <div className="text-sm text-foreground/80">
                已选择 <span className="font-semibold text-primary">{plan.accounts.length}</span> 个账号
              </div>
              {plan.accounts.length > 0 && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 text-xs text-white hover:text-white hover:bg-black"
                  onClick={() => setPlan(prev => ({ ...prev, accounts: [] }))}
                >
                  全部取消
                </Button>
              )}
            </div>

            {/* 账号表格 */}
            <div className="border border-border/70 rounded-lg overflow-hidden">
              <div className="bg-card/40">
                <div className="grid grid-cols-[40px_60px_1fr_150px_100px_80px_60px] gap-3 px-4 py-3 text-xs font-medium text-muted-foreground border-b border-border/70">
                  <div className="text-center">#</div>
                  <div>头像</div>
                  <div>账号名称</div>
                  <div>账号ID</div>
                  <div>平台</div>
                  <div className="text-center">状态</div>
                  <div className="text-center">选择</div>
                </div>
              </div>

              {drawerPaginatedAccounts.length > 0 ? (
                <div className="divide-y divide-border/70">
                  {drawerPaginatedAccounts.map((account, index) => {
                    const isSelected = plan.accounts.includes(account.id)
                    const displayName = getAccountDisplayName(account)
                    const globalIndex = (accountDrawerPage - 1) * accountDrawerPerPage + index + 1

                    // 根据 login_status 判断账号是否异常
                    const loginStatus = (account as any).login_status || "unknown"
                    const platform = account.platform

                    // B站特殊处理：无论 login_status 是什么，都默认视为正常（因为使用biliup库）
                    let isValidStatus: boolean
                    let statusText: string
                    let statusVariant: "outline" | "destructive"

                    if (platform === "bilibili") {
                      // B站账号始终显示为正常
                      isValidStatus = true
                      statusText = "正常"
                      statusVariant = "outline"
                    } else {
                      // 其他平台根据 login_status 判断
                      if (loginStatus === "logged_in") {
                        isValidStatus = true
                        statusText = "正常"
                        statusVariant = "outline"
                      } else if (loginStatus === "session_expired") {
                        isValidStatus = false
                        statusText = "掉线"
                        statusVariant = "destructive"
                      } else {
                        isValidStatus = false
                        statusText = "待检测"
                        statusVariant = "outline"
                      }
                    }

                    const isExpired = !isValidStatus

                    return (
                      <div
                        key={account.id}
                        className={cn(
                          "grid grid-cols-[40px_60px_1fr_150px_100px_80px_60px] gap-3 px-4 py-3 items-center hover:bg-accent/40 transition-colors cursor-pointer",
                          isSelected && "bg-black",
                          isExpired && "opacity-60"
                        )}
                        onClick={() => toggleAccount(account.id)}
                      >
                        <div className="text-center text-xs text-foreground/40">
                          {globalIndex}
                        </div>
                        <div className="relative w-10 h-10">
                          <div className={cn(
                            "w-10 h-10 rounded-full bg-black flex items-center justify-center border overflow-hidden",
                            isExpired ? "border-border" : "border-border/70"
                          )}>
                            {account.avatar ? (
                              <img
                                src={account.avatar}
                                alt={displayName || "Avatar"}
                                className="object-cover w-full h-full"
                                referrerPolicy="no-referrer"
                              />
                            ) : (
                              <span className="text-sm font-medium">{(displayName || "U").slice(0, 1)}</span>
                            )}
                          </div>
                          <div className="absolute -bottom-0.5 -right-0.5 w-4 h-4 rounded-full bg-black border border-border/70 flex items-center justify-center p-0.5">
                            <Image
                              src={PLATFORMS.find(p => p.key === (account.platform as any))?.icon ?? "/Tiktok.svg"}
                              alt={account.platform ?? "平台"}
                              width={12}
                              height={12}
                              className="object-contain"
                            />
                          </div>
                        </div>
                        <div className="min-w-0">
                          <div className={cn(
                            "text-sm font-medium truncate",
                            isSelected ? "text-primary" : isExpired ? "text-muted-foreground" : "text-foreground"
                          )}>
                            {displayName}
                          </div>
                        </div>
                        <div className={cn("text-xs truncate", isExpired ? "text-foreground/30" : "text-muted-foreground")}>
                          {account.user_id || "未知"}
                        </div>
                        <div className={cn("text-xs truncate", isExpired ? "text-foreground/40" : "text-muted-foreground")}>
                          {PLATFORMS.find(p => p.key === account.platform)?.name || account.platform}
                        </div>
                        <div className="flex justify-center">
                          <Badge
                            variant={statusVariant}
                            className={cn(
                              "text-[10px] h-5 px-1.5",
                              statusVariant === "outline" && "bg-black border-border text-white"
                            )}
                          >
                            {statusText}
                          </Badge>
                        </div>
                        <div className="flex justify-center">
                          <div
                            className={cn(
                              "w-5 h-5 rounded border flex items-center justify-center transition-all",
                              isSelected
                                ? "bg-primary border-primary"
                                : "border-border hover:border-border"
                            )}
                          >
                            {isSelected && <Check className="w-3 h-3 text-background" />}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="py-12 text-center text-foreground/40 text-sm">
                  {accountSearchKeyword ? "没有找到匹配的账号" : "暂无可用账号"}
                </div>
              )}
            </div>

            {/* 分页控件 */}
            {totalDrawerPages > 1 && (
              <div className="flex items-center justify-between pt-2">
                <div className="text-xs text-muted-foreground">
                  显示 {(accountDrawerPage - 1) * accountDrawerPerPage + 1} - {Math.min(accountDrawerPage * accountDrawerPerPage, drawerFilteredAccounts.length)} / 共 {drawerFilteredAccounts.length} 个账号
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setAccountDrawerPage(p => Math.max(1, p - 1))}
                    disabled={accountDrawerPage === 1}
                    className="h-7 text-xs border-border/70 bg-black hover:bg-accent/50"
                  >
                    上一页
                  </Button>
                  <div className="text-xs text-muted-foreground">
                    {accountDrawerPage} / {totalDrawerPages}
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setAccountDrawerPage(p => Math.min(totalDrawerPages, p + 1))}
                    disabled={accountDrawerPage === totalDrawerPages}
                    className="h-7 text-xs border-border/70 bg-black hover:bg-accent/50"
                  >
                    下一页
                  </Button>
                </div>
              </div>
            )}

            {/* 底部操作按钮 */}
            <div className="flex items-center justify-end gap-3 pt-4 border-t border-border/70">
              <Button
                variant="ghost"
                onClick={() => setAccountDrawerOpen(false)}
                className="text-foreground/70 hover:text-foreground"
              >
                取消
              </Button>
              <Button
                onClick={() => setAccountDrawerOpen(false)}
                className="bg-primary text-primary-foreground hover:bg-primary/90"
              >
                确定 ({plan.accounts.length})
              </Button>
            </div>
          </div>
        </SheetContent>
      </Sheet>
    </div>
  )
}
