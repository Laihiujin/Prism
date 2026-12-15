"use client"

import { useCallback, useEffect, useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Input } from "@/components/ui/input"
import { useToast } from "@/components/ui/use-toast"
import { AccountBrowserBackendCard } from "@/components/settings/account-browser-backend"
import { backendBaseUrl } from "@/lib/env"
import { AIServiceProviderCard } from "@/components/settings/ai-service-provider-card"
import { HermesProviderCard } from "@/components/settings/hermes-provider-card"
import { HermesDashboardAuthCard } from "@/components/settings/hermes-dashboard-auth-card"
import { PublicAccessCard } from "@/components/settings/public-access-card"
import { RemoteDesktopSettingsCard } from "@/components/settings/remote-desktop-settings"
import { BotModelStatusCard } from "@/components/settings/bot-model-status-card"
import { TikHubApiKeyCard } from "@/components/settings/tikhub-api-key-card"
import { DataCleanupCard } from "@/components/settings/data-cleanup-card"
import { isModuleVisible } from "@/lib/module-visibility"
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bot,
  Cookie,
  Database,
  Download,
  FileText,
  Globe,
  HardDrive,
  KeyRound,
  Landmark,
  Loader2,
  Power,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Trash2,
  Video,
} from "lucide-react"
import { ConfirmModal } from "./components/ConfirmModal"
import { ActionRow } from "./components/ActionRow"
import {
  type PlatformBrowserChoice,
  type PlatformBrowserKey,
  type PlatformProxyChoice,
  type PlatformProxyKey,
  useSettingsActions,
} from "./hooks/useSettingsActions"

type SectionKey =
  | "overview"
  | "models"
  | "browsers"
  | "processes"
  | "storage"
  | "apikeys"
  | "safety"

type ConfirmState = {
  open: boolean
  title: string
  description: string
  confirmText?: string
  requireInput?: boolean
  onConfirm: () => Promise<void> | void
  variant?: "default" | "danger"
}

const statusLabels: Record<string, string> = {
  frontend: "前端",
  backend: "后端",
  pm2: "PM2",
  automation_worker: "Automation Worker",
  celery_worker: "Celery Worker",
  hermes_gateway: "Hermes Gateway",
  hermes_dashboard: "Hermes Dashboard",
  hermes_webui: "Hermes WebUI",
  prism_frontend: "Web 前端",
  redis: "Redis",
}

const sectionMeta: Array<{
  key: SectionKey
  label: string
  description: string
  icon: typeof Activity
}> = [
  { key: "overview", label: "运行概览", description: "运行时与服务状态", icon: Activity },
  { key: "models", label: "模型接入", description: "Hermes 模型与提供商", icon: Bot },
  { key: "browsers", label: "浏览器管理", description: "运行时与浏览器资源", icon: Globe },
  { key: "processes", label: "进程管理", description: "重启、停止与退出", icon: RotateCcw },
  { key: "storage", label: "数据清理", description: "缓存、账号与素材", icon: Database },
  { key: "apikeys", label: "API 密钥", description: "数据接口与第三方 Key", icon: KeyRound },
  { key: "safety", label: "应急工具", description: "自检、导出与强制停止", icon: AlertTriangle },
]

const platformBrowserRows: Array<{
  key: PlatformBrowserKey
  label: string
  description: string
}> = [
  { key: "douyin", label: "抖音", description: "创作中心、登录校验和发布链路" },
  { key: "kuaishou", label: "快手", description: "账号登录、Cookie 复用和上传链路" },
  { key: "xiaohongshu", label: "小红书", description: "创作者中心与内容发布流程" },
  { key: "channels", label: "视频号", description: "Channels / Tencent 统一浏览器配置" },
  { key: "bilibili", label: "B 站", description: "创作中心与稿件发布流程" },
]

const platformBrowserLabels: Record<PlatformBrowserChoice, string> = {
  auto: "自动",
  chromium: "Chromium",
  firefox: "Firefox",
}

const defaultPlatformBrowserPreferences: Record<PlatformBrowserKey, PlatformBrowserChoice> = {
  douyin: "chromium",
  kuaishou: "chromium",
  xiaohongshu: "chromium",
  channels: "chromium",
  bilibili: "chromium",
}

const platformProxyRows: Array<{
  key: PlatformProxyKey
  label: string
  description: string
}> = [
  { key: "douyin", label: "抖音", description: "强制直连大陆，不走本机 VPN，避免访问卡顿" },
  { key: "kuaishou", label: "快手", description: "强制直连大陆，不走本机 VPN" },
  { key: "xiaohongshu", label: "小红书", description: "强制直连大陆，不走本机 VPN，避免访问卡顿" },
  { key: "channels", label: "视频号", description: "Channels / Tencent 统一浏览器代理配置" },
  { key: "bilibili", label: "B 站", description: "强制直连大陆，不走本机 VPN" },
]

const platformProxyLabels: Record<PlatformProxyChoice, string> = {
  direct: "直连(不走 VPN)",
  inherit: "跟随系统(走代理)",
}

const defaultPlatformProxyPreferences: Record<PlatformProxyKey, PlatformProxyChoice> = {
  douyin: "direct",
  kuaishou: "direct",
  xiaohongshu: "direct",
  channels: "direct",
  bilibili: "direct",
}

function SectionSwitcher({
  activeSection,
  onSelect,
}: {
  activeSection: SectionKey
  onSelect: (section: SectionKey) => void
}) {
  return (
    <div className="rounded-2xl border border-border/70 bg-card p-2">
      <div className="flex flex-wrap gap-1.5">
        {sectionMeta.map((section) => {
          const Icon = section.icon
          const isActive = activeSection === section.key
          return (
            <button
              key={section.key}
              type="button"
              onClick={() => onSelect(section.key)}
              className={[
                "min-w-[118px] flex-1 rounded-xl border px-3 py-2.5 text-left transition-colors",
                isActive
                  ? "border-border bg-black"
                  : "border-border/70 bg-card hover:bg-accent/40",
              ].join(" ")}
            >
              <div className="flex items-start gap-2.5">
                <div
                  className={[
                    "mt-0.5 rounded-lg p-1.5",
                    isActive ? "bg-black text-foreground" : "bg-card text-foreground/70",
                  ].join(" ")}
                >
                  <Icon className="h-3.5 w-3.5" />
                </div>
                <div className="min-w-0">
                  <div className={isActive ? "text-sm font-medium text-foreground" : "text-sm font-medium text-foreground/90"}>
                    {section.label}
                  </div>
                  <div className="mt-1 text-[11px] leading-4 text-muted-foreground">{section.description}</div>
                </div>
              </div>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function StatCard({
  label,
  value,
  hint,
}: {
  label: string
  value: string
  hint?: string
}) {
  return (
    <div className="rounded-xl border border-border/70 bg-card p-4">
      <div className="text-sm text-muted-foreground">{label}</div>
      <div className="mt-2 text-lg font-semibold text-foreground">{value}</div>
      {hint ? <div className="mt-2 text-xs text-foreground/45">{hint}</div> : null}
    </div>
  )
}

function getErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export default function SettingsPage() {
  const { toast } = useToast()
  const {
    appInfo,
    status,
    refreshStatus,
    restartAll,
    restartBackend,
    restartFrontend,
    stopAll,
    setBrowserHeadless,
    setAutomationRuntime,
    setBrowserBackendDefault,
    quitApp,
    clearMaterials,
    clearAccounts,
    clearBrowser,
    clearCache,
    clearVideoData,
    clearAnalyticsData,
    clearOfficialData,
    clearSentimentData,
    runSelfCheck,
    forceKillProcesses,
    exportLogs,
    setPlatformBrowserPreference,
    setCreatorCenterBrowserPreference,
    setPlatformProxyPreference,
    loading,
    isElectronApp,
  } = useSettingsActions()

  const [activeSection, setActiveSection] = useState<SectionKey>("overview")
  const [extraCleanLoading, setExtraCleanLoading] = useState<Record<string, boolean>>({})
  const [confirmModal, setConfirmModal] = useState<ConfirmState>({
    open: false,
    title: "",
    description: "",
    onConfirm: () => {},
  })

  const handleConfirm = async () => {
    try {
      await confirmModal.onConfirm()
      setConfirmModal((prev) => ({ ...prev, open: false }))
    } catch (error: unknown) {
      toast({
        title: "操作失败",
        description: getErrorMessage(error) || "请求失败",
        variant: "destructive",
      })
    }
  }

  const serviceEntries = Object.entries(status ?? {}).filter(([, value]) => value)
  const [showCookieImport, setShowCookieImport] = useState(false)
  useEffect(() => {
    try {
      setShowCookieImport(window.localStorage.getItem("prism.account.showCookieImport") === "1")
    } catch {
      setShowCookieImport(false)
    }
  }, [])
  const handleToggleCookieImport = (checked: boolean) => {
    setShowCookieImport(checked)
    try {
      window.localStorage.setItem("prism.account.showCookieImport", checked ? "1" : "0")
      window.dispatchEvent(new Event("prism:cookie-import-toggle"))
    } catch {
      // ignore storage errors
    }
    toast({
      title: checked ? "已显示「导入 Cookie」入口" : "已隐藏「导入 Cookie」入口",
      description: checked ? "前往账号管理页右上角即可通过 Cookie 添加账号。" : "账号管理页已隐藏 Cookie 导入按钮。",
    })
  }
  const [installedBrowsers, setInstalledBrowsers] = useState<
    Array<{ id: string; name: string; kind: string; executablePath: string }>
  >([])
  // 每个平台真正会启动的组件（后端解析结果），用于显示"当前生效"
  const [platformEffective, setPlatformEffective] = useState<
    Record<
      string,
      {
        id?: string
        name?: string
        kind?: string
        explicit?: boolean
        preference?: string
        source?: string
        matchesPreference?: boolean
        error?: string
      }
    >
  >({})
  // 创作者中心浏览器：全局单一切换（默认 firefox），与平台发布偏好分开
  const [creatorCenter, setCreatorCenter] = useState<{
    preference?: string
    effective?: {
      id?: string
      name?: string
      kind?: string
      explicit?: boolean
      preference?: string
      error?: string
    }
  }>({})
  // 全局 active 组件：只在平台解析不到时兜底显示，不再单独提供"全局应用"入口
  const [activeBrowser, setActiveBrowser] = useState<{ provider: string; name: string; executablePath: string; kind?: string }>()
  useEffect(() => {
    const controller = new AbortController()
    fetch(`${backendBaseUrl}/api/v1/system/browser-runtime/status`, { signal: controller.signal, cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        const active = data?.browserRuntimeInfo?.providerRegistry?.active
        if (active) setActiveBrowser(active)
      })
      .catch(() => undefined)
    return () => controller.abort()
  }, [])
  // 已安装组件 + 每个平台实际会启动的组件；保存平台选择后重新拉取，"当前生效"不再停留在旧值
  const loadBrowserAvailability = useCallback((signal?: AbortSignal) => {
    return fetch(`${backendBaseUrl}/api/v1/system/browser-runtime/available-browsers`, {
      signal,
      cache: "no-store",
    })
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (Array.isArray(data?.browsers)) setInstalledBrowsers(data.browsers)
        if (data?.platformEffective && typeof data.platformEffective === "object") {
          setPlatformEffective(data.platformEffective)
        }
        if (data?.creatorCenter) setCreatorCenter(data.creatorCenter)
      })
      .catch(() => undefined)
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    void loadBrowserAvailability(controller.signal)
    return () => controller.abort()
  }, [loadBrowserAvailability])
  // 下拉选项：自动（不固定引擎）/ Chromium / Firefox / 每个已安装组件。
  // 引擎级选项只写引擎名，不再把组件名塞进标签——同一组件在下面已有单独一行，
  // 否则会出现「Chromium（当前默认组件：Hibbiki …）」和「Hibbiki …」两条一模一样的选项。
  // 注：provider 前缀从 id 前缀推出（available-browsers 的 id 就是 provider@version）。
  const installedBrowserOptions: string[] = [
    "auto",
    "chromium",
    "firefox",
    ...installedBrowsers.map((item) => `browser:${item.id}`),
  ]
  /** 组件名去掉名字前缀，只留版本/渠道（「Hibbiki Chromium v157…」→「v157…」） */
  const shortComponentName = (item: { id: string; name: string }): string => {
    const prefix = item.id.split("@")[0]
    if (prefix && item.name.startsWith(prefix)) {
      const rest = item.name.slice(prefix.length).trim()
      if (rest) return rest
    }
    return item.name
  }
  const browserOptionLabel = (value: string): string => {
    if (value.startsWith("browser:")) {
      const id = value.slice("browser:".length)
      const item = installedBrowsers.find((entry) => entry.id === id)
      if (!item) return `组件 ${id}`
      // 固定到具体组件：只显示这一版本身（名字前缀去掉，避免整句重复 provider 名）
      return `固定到 ${shortComponentName(item)}`
    }
    const base = platformBrowserLabels[value as PlatformBrowserChoice] ?? value
    if (value !== "chromium" && value !== "firefox") return base
    const defaultItem = installedBrowsers.find((item) => item.kind === value)
    // 引擎级别项只标出「默认是哪个版本」，不整句复制组件名
    return defaultItem ? `${base}（默认 ${shortComponentName(defaultItem)}）` : base
  }
  /** 平台实际会启动的组件名（后端 resolve_for_platform 的结果），拿不到时退回全局组件名 */
  const effectiveBrowserLabel = (platform: string): string => {
    const entry = platformEffective[platform]
    if (entry?.error) return "无可用组件"
    if (entry?.name) return entry.name
    return activeBrowser?.name || "默认 Chromium 组件"
  }

  const browserRuntimeInfo = appInfo?.browserRuntimeInfo
  const currentRuntime =
    appInfo?.runtimeSettings?.automationRuntime ?? browserRuntimeInfo?.preferredRuntime ?? "patchright"
  const browserHeadless = appInfo?.runtimeSettings?.browserHeadless
  const browserBackendDefault = appInfo?.runtimeSettings?.browserBackendDefault ?? "patchright"
  const [douyinLoginMode, setDouyinLoginMode] = useState<string>("browser")
  const [douyinModeLoading, setDouyinModeLoading] = useState(false)
  const [celeryConcurrency, setCeleryConcurrency] = useState<string>("")
  const [celeryConcurrencyMax, setCeleryConcurrencyMax] = useState(512)
  const [celeryConcurrencyLoading, setCeleryConcurrencyLoading] = useState(false)
  const [analyticsCleanPlatform, setAnalyticsCleanPlatform] = useState<string>("")
  const [analyticsCleanLoading, setAnalyticsCleanLoading] = useState(false)
  const [analyticsCleanDays, setAnalyticsCleanDays] = useState<string>("")

  useEffect(() => {
    let mounted = true
    ;(async () => {
      try {
        const res = await fetch("/api/v1/system/celery-concurrency", { cache: "no-store" })
        const payload = await res.json()
        if (mounted && payload?.concurrency) {
          setCeleryConcurrency(String(payload.concurrency))
          if (payload.max) setCeleryConcurrencyMax(Number(payload.max))
        }
      } catch {
        /* 忽略 */
      }
    })()
    return () => {
      mounted = false
    }
  }, [])

  const saveCeleryConcurrency = async () => {
    const value = Number(celeryConcurrency)
    if (!Number.isInteger(value) || value < 1 || value > celeryConcurrencyMax) {
      toast({ variant: "destructive", title: "并发数无效", description: `请输入 1–${celeryConcurrencyMax} 的整数` })
      return
    }
    setCeleryConcurrencyLoading(true)
    try {
      const res = await fetch("/api/v1/system/celery-concurrency", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ concurrency: value }),
      })
      const payload = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(payload?.detail || "设置失败")
      if (!payload.restarted) throw new Error(payload.error || "已保存，但 prism-celery 未能自动重启")
      toast({ title: "已更新发布并发数", description: `prism-celery 已按 ${value} 个并发重启` })
    } catch (err) {
      toast({ variant: "destructive", title: "设置失败", description: getErrorMessage(err) })
    } finally {
      setCeleryConcurrencyLoading(false)
    }
  }

  const cleanAnalyticsCache = async () => {
    const days = Number(analyticsCleanDays)
    const hasDays = Number.isFinite(days) && days > 0
    // 后端拒绝无条件的全表删除；必须指定平台或时间范围
    if (!analyticsCleanPlatform) {
      toast({
        variant: "destructive",
        title: "请缩小清理范围",
        description: "请选择具体平台；不提供跨平台批量清理。",
      })
      return
    }
    setAnalyticsCleanLoading(true)
    try {
      const body: Record<string, unknown> = { platform: analyticsCleanPlatform }
      if (hasDays) {
        // 后端按 collected_at 日期过滤：删除 N 天以前的缓存
        const cutoff = new Date(Date.now() - days * 24 * 60 * 60 * 1000)
        body.before_date = cutoff.toISOString().slice(0, 10)
      }
      const res = await fetch("/api/analytics/videos", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload || payload.success === false) {
        throw new Error(payload?.error || `清理失败（HTTP ${res.status}）`)
      }
      toast({ title: "分析缓存已清理", description: payload.message || "完成" })
    } catch (err) {
      toast({ variant: "destructive", title: "清理失败", description: getErrorMessage(err) })
    } finally {
      setAnalyticsCleanLoading(false)
    }
  }

  const runSystemCleanup = async (key: string, endpoint: string, successTitle: string) => {
    setExtraCleanLoading((prev) => ({ ...prev, [key]: true }))
    try {
      const res = await fetch(endpoint, { method: "POST" })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(payload?.detail || payload?.error || `清理失败（HTTP ${res.status}）`)
      toast({ title: successTitle, description: payload?.message || "完成" })
    } catch (err) {
      toast({ variant: "destructive", title: "清理失败", description: getErrorMessage(err) })
    } finally {
      setExtraCleanLoading((prev) => ({ ...prev, [key]: false }))
    }
  }

  useEffect(() => {
    let mounted = true
    ;(async () => {
      try {
        const res = await fetch("/api/v1/system/douyin-login-mode", { cache: "no-store" })
        const payload = await res.json()
        if (mounted && payload?.mode) setDouyinLoginMode(String(payload.mode))
      } catch {
        /* 忽略 */
      }
    })()
    return () => {
      mounted = false
    }
  }, [])

  const updateDouyinLoginMode = async (mode: string) => {
    setDouyinModeLoading(true)
    try {
      const res = await fetch("/api/v1/system/douyin-login-mode", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      })
      const payload = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(payload?.detail || "设置失败")
      setDouyinLoginMode(mode)
      toast({
        title: "已切换抖音登录模式",
        description: mode === "http" ? "逆向 HTTP（测试）· 需重启后端生效" : "浏览器（正式/当前模拟）· 需重启后端生效",
      })
    } catch (err) {
      toast({ variant: "destructive", title: "设置失败", description: getErrorMessage(err) })
    } finally {
      setDouyinModeLoading(false)
    }
  }
  const platformBrowserPreferences = {
    ...defaultPlatformBrowserPreferences,
    ...(appInfo?.runtimeSettings?.platformBrowserPreferences ?? {}),
  }
  const platformProxyPreferences = {
    ...defaultPlatformProxyPreferences,
    ...(appInfo?.runtimeSettings?.platformProxyPreferences ?? {}),
  }

  const runtimeModeLabel = !isElectronApp
    ? "网页模式"
    : appInfo == null
      ? "读取中"
      : appInfo.isPackaged
        ? "正式版"
        : "开发版"

  const openConfirm = (config: Omit<ConfirmState, "open">) => {
    setConfirmModal({
      open: true,
      ...config,
    })
  }

  const renderOverview = () => (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <StatCard label="版本" value={appInfo?.version || "-"} />
        <StatCard label="模式" value={runtimeModeLabel} />
        <StatCard
          label="默认自动化运行时"
          value="Patchright"
          hint={browserRuntimeInfo?.activeRuntime ? `当前生效: ${browserRuntimeInfo.activeRuntime}` : "当前未就绪"}
        />
      </div>

      {/* CMS 后台入口：登录模式 / 无头等系统配置都在 CMS 页 */}
      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <Globe className="h-5 w-5 text-foreground/70" />
            CMS 后台
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            抖音登录模式与浏览器无头模式等运行配置集中在 CMS 后台页。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={() => window.open("/cms", "_self")} variant="secondary" className="border-border/70 bg-card text-foreground hover:bg-accent/40">
              <Activity className="mr-2 h-4 w-4" />
              打开 CMS 后台
            </Button>
            <Button onClick={() => window.open("/cms", "_blank")} variant="ghost" className="border-border/70 bg-black text-foreground hover:bg-accent/40">
              <FileText className="mr-2 h-4 w-4" />
              新标签页打开
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <Cookie className="h-5 w-5 text-foreground/70" />
            账号入口开关
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            控制账号管理页的高级操作入口显示，默认保持界面简洁。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center justify-between gap-4 rounded-xl border border-border/70 bg-card px-4 py-3">
            <div className="space-y-0.5">
              <div className="text-sm font-medium text-foreground">显示「导入 Cookie」添加账号入口</div>
              <div className="text-xs text-muted-foreground">
                关闭时隐藏账号管理页的「导入 Cookie」按钮；开启后可直接粘贴浏览器 Cookie 添加账号。
              </div>
            </div>
            <Switch checked={showCookieImport} onCheckedChange={handleToggleCookieImport} />
          </div>
        </CardContent>
      </Card>

      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <Activity className="h-5 w-5 text-foreground/70" />
            运行状态
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            服务健康、浏览器缓存目录和桌面退出行为一并放到这里。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div className="rounded-xl border border-border/70 bg-card p-4">
              <div className="text-sm text-muted-foreground">浏览器缓存目录</div>
              <div className="mt-2 break-all font-mono text-xs text-foreground/80">
                {browserRuntimeInfo?.browsersPath || appInfo?.automationBrowserPath || "-"}
              </div>
            </div>
            <div className="rounded-xl border border-border/70 bg-card p-4">
              <div className="text-sm text-muted-foreground">退出行为</div>
              <div className="mt-2 text-sm font-medium text-foreground">退出应用时停止所有受管进程</div>
              <div className="mt-2 text-xs text-muted-foreground">适用于托盘退出与强制关闭前的统一预期。</div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {serviceEntries.length > 0 ? (
              serviceEntries.map(([key, value]) => (
                <div key={key} className="rounded-xl border border-border/70 bg-card p-4">
                  <div className="flex items-center justify-between gap-3">
                    <div className="font-medium text-foreground">{statusLabels[key] || key}</div>
                    <Badge
                      variant="outline"
                      className={
                        value?.running
                          ? "border-border bg-black text-foreground"
                          : "border-border/70 bg-card text-muted-foreground"
                      }
                    >
                      {value?.running ? "运行中" : "已停止"}
                    </Badge>
                  </div>
                  <div className="mt-3 space-y-1 text-sm text-muted-foreground">
                    <div>PID: {value?.pid ?? "-"}</div>
                    <div>外部进程: {value?.external ? "是" : "否"}</div>
                  </div>
                </div>
              ))
            ) : (
              <div className="rounded-xl border border-dashed border-border/70 bg-card/20 p-4 text-sm text-muted-foreground md:col-span-2 xl:col-span-3">
                当前还没有读取到运行状态。
              </div>
            )}
          </div>

          <div className="flex flex-wrap gap-3">
            <Button
              onClick={() => window.open("/api/v1/system/logs", "_blank")}
              variant="secondary"
              className="border-border/70 bg-card text-foreground hover:bg-accent/40"
            >
              <FileText className="mr-2 h-4 w-4" />
              查看日志
            </Button>
            <Button
              onClick={() =>
                openConfirm({
                  title: "退出应用",
                  description: "这会关闭桌面应用、移除托盘图标，并停止当前所有受管进程。",
                  onConfirm: quitApp,
                  variant: "danger",
                })
              }
              disabled={loading.quitApp}
              variant="secondary"
              className="border-border/70 bg-card text-foreground hover:bg-accent/40"
            >
              {loading.quitApp ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  退出中
                </>
              ) : (
                <>
                  <Power className="mr-2 h-4 w-4" />
                  退出并停止所有进程
                </>
              )}
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  )

  const renderModels = () => (
    <div className="space-y-6">
      <HermesProviderCard />
      <BotModelStatusCard />
      <HermesDashboardAuthCard />
      <AIServiceProviderCard
        serviceType="chat"
        title="标题生成 / 对话模型"
        description="用于标题 AI 生成、文案润色与对话交互的模型提供商（对应 chat 服务）。"
        defaultOpen={false}
        providerOptions={[
          { value: "openai_compatible", label: "OpenAI Compatible" },
          { value: "openai", label: "OpenAI" },
          { value: "siliconflow", label: "SiliconFlow" },
          { value: "volcengine", label: "Volcengine" },
        ]}
        note="这里写入 chat 服务配置，素材编辑器的“标题 AI 生成”会直接使用它。请确认账户余额充足，避免 402 计费错误。"
      />
      <AIServiceProviderCard
        serviceType="cover_generation"
        title="图片生成"
        description="管理封面图、配图和图像生成模型提供商。"
        defaultOpen={false}
        providerOptions={[
          { value: "siliconflow", label: "SiliconFlow" },
          { value: "volcengine", label: "Volcengine" },
          { value: "openai_compatible", label: "OpenAI Compatible" },
          { value: "openai", label: "OpenAI" },
        ]}
        note="这里写入 cover_generation 服务配置，保持与现有封面生成链路一致。"
      />
      <AIServiceProviderCard
        serviceType="video_generation"
        title="视频生成"
        description="管理文生视频和视频生成模型提供商。"
        defaultOpen={false}
        providerOptions={[
          { value: "runwayml", label: "Runway" },
          { value: "pika", label: "Pika" },
          { value: "siliconflow", label: "SiliconFlow" },
          { value: "openai_compatible", label: "OpenAI Compatible" },
        ]}
        note="这里写入 video_generation 服务配置；测试连接会按后端现有视频生成探活逻辑执行。"
      />
      <AIServiceProviderCard
        serviceType="speech_recognition"
        title="语音接入"
        description="当前接入的是语音识别 / 转写模型，不伪装成并不存在的 TTS 配置。"
        defaultOpen={false}
        providerOptions={[
          { value: "openai", label: "OpenAI" },
          { value: "siliconflow", label: "SiliconFlow" },
          { value: "volcengine", label: "Volcengine" },
          { value: "openai_compatible", label: "OpenAI Compatible" },
        ]}
        note="这里写入 speech_recognition 服务配置，供语音识别和转写链路直接复用。"
      />
    </div>
  )

  const renderBrowsers = () => (
    <div className="space-y-6">
      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <Globe className="h-5 w-5 text-foreground/70" />
            运行时与环境
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            这里处理默认自动化运行时、Python 环境和浏览器缓存目录。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="rounded-xl border border-border/70 bg-card p-4">
            <div className="text-sm text-muted-foreground">当前 Python 环境</div>
            <div className="mt-2 break-all font-mono text-xs text-foreground/80">
              {browserRuntimeInfo?.pythonPath || "检测中..."}
            </div>
            <div className="mt-4 text-sm text-muted-foreground">浏览器缓存目录</div>
            <div className="mt-2 break-all font-mono text-xs text-foreground/80">
              {browserRuntimeInfo?.browsersPath || appInfo?.automationBrowserPath || "检测中..."}
            </div>
            {!isElectronApp ? (
              <div className="mt-4 text-xs text-muted-foreground">
                当前为网页模式：可查看并安装组件，但默认运行时切换仅桌面版可用。
              </div>
            ) : null}
          </div>

          <div className="rounded-xl border border-border/70 bg-card p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-sm text-muted-foreground">默认浏览器后端</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  未绑定后端的账号使用此设置；网页版与桌面版都能切换，新的浏览器会话立即生效。
                </div>
              </div>
              <div className="flex flex-wrap gap-3">
                {(["patchright", "persona"] as const).map((backend) => (
                  <Button
                    key={backend}
                    variant={browserBackendDefault === backend ? "default" : "secondary"}
                    disabled={loading.setAutomationRuntime}
                    onClick={() => void setBrowserBackendDefault(backend)}
                  >
                    {backend === "patchright" ? "Patchright" : "Persona"}
                  </Button>
                ))}
              </div>
            </div>
          </div>

          <AccountBrowserBackendCard />

          <div className="flex items-center justify-between gap-4 rounded-xl border border-border/70 bg-card p-4">
            <div className="min-w-0">
              <div className="font-medium text-foreground">Chromium 无头模式</div>
              <div className="mt-1 text-xs text-muted-foreground">切换后会自动重启受管服务，使自动化行为保持一致。</div>
            </div>
            <div className="flex shrink-0 items-center gap-3">
              {loading.setBrowserHeadless ? <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /> : null}
              <Switch
                checked={browserHeadless === true}
                disabled={loading.setBrowserHeadless || typeof browserHeadless !== "boolean"}
                onCheckedChange={(checked) => void setBrowserHeadless(checked)}
                aria-label="切换无头模式"
              />
            </div>
          </div>

          <div className="rounded-xl border border-border/70 bg-card p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="font-medium text-foreground">抖音登录模式</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  浏览器（正式/当前模拟）为默认；「逆向 HTTP」为测试路径，确认可用后再切换。修改后需重启后端生效。
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                {douyinModeLoading ? <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /> : null}
                <Button
                  variant={douyinLoginMode === "browser" ? "default" : "secondary"}
                  className={douyinLoginMode === "browser" ? "border-border/80 bg-black text-foreground" : "border-border/70 bg-card text-foreground hover:bg-accent/40"}
                  disabled={douyinModeLoading}
                  onClick={() => void updateDouyinLoginMode("browser")}
                >
                  浏览器（正式/当前模拟）
                </Button>
                <Button
                  variant={douyinLoginMode === "http" ? "default" : "secondary"}
                  className={douyinLoginMode === "http" ? "border-border/80 bg-black text-foreground" : "border-border/70 bg-card text-foreground hover:bg-accent/40"}
                  disabled={douyinModeLoading}
                  onClick={() => void updateDouyinLoginMode("http")}
                >
                  逆向 HTTP（测试）
                </Button>
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-border/70 bg-card p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="font-medium text-foreground">发布任务并发数</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  同时执行的发布任务数（不同账号并行，同一账号始终串行）。保存后自动重启 prism-celery，执行中的任务会重新排队。
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                {celeryConcurrencyLoading ? <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /> : null}
                <input
                  type="number"
                  min={1}
                  max={celeryConcurrencyMax}
                  value={celeryConcurrency}
                  disabled={celeryConcurrencyLoading}
                  onChange={(event) => setCeleryConcurrency(event.target.value)}
                  aria-label="发布任务并发数"
                  className="h-9 w-24 rounded-md border border-border bg-background px-3 text-sm text-foreground"
                />
                <Button
                  variant="secondary"
                  className="border-border/70 bg-card text-foreground hover:bg-accent/40"
                  disabled={celeryConcurrencyLoading || !celeryConcurrency}
                  onClick={() => void saveCeleryConcurrency()}
                >
                  保存并重启
                </Button>
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-border/70 bg-card p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-sm text-muted-foreground">默认自动化运行时</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  Prism 统一使用 Patchright，确保登录、发布与队列任务采用同一自动化行为。
                </div>
              </div>
              <div className="flex flex-wrap gap-3">
                <Button
                  variant={currentRuntime === "patchright" ? "default" : "secondary"}
                  className={currentRuntime === "patchright" ? "border-border/80 bg-black text-foreground" : "border-border/70 bg-card text-foreground hover:bg-accent/40"}
                  disabled={loading.setAutomationRuntime || !isElectronApp}
                  onClick={() => void setAutomationRuntime("patchright")}
                >
                  {loading.setAutomationRuntime && currentRuntime === "patchright" ? (
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  ) : null}
                  Patchright
                </Button>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* 统一访问创作者中心的浏览器：全局单一切换，默认 firefox；与下方平台发布偏好互不影响 */}
      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="text-foreground">统一访问创作者中心的浏览器</CardTitle>
          <CardDescription className="text-muted-foreground">
            打开创作者中心（远程浏览器面板查看账号后台）统一使用此浏览器，默认 Firefox。
            与下方「平台浏览器偏好」互不影响：平台偏好只管各平台的发布与登录链路。
            只允许项目内嵌浏览器组件，本机安装的浏览器与 Chrome for Testing 已禁用。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded-full border border-border/70 bg-card px-2 py-1 text-foreground/65">
              当前生效：{creatorCenter.effective?.name || "默认 Firefox 组件"}
            </span>
            {creatorCenter.effective?.error && (
              <span
                className="rounded-full border border-destructive/40 bg-destructive/10 px-2 py-1 text-destructive"
                title={creatorCenter.effective?.error}
              >
                不可用：启动会报错（不会换成其他组件）
              </span>
            )}
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <Select
              value={creatorCenter.preference || "firefox"}
              onValueChange={(value) =>
                void setCreatorCenterBrowserPreference(value as PlatformBrowserChoice).finally(
                  () => void loadBrowserAvailability()
                )
              }
              disabled={loading.setPlatformBrowser}
            >
              <SelectTrigger className="h-10 w-72 rounded-lg border-border/70 bg-card">
                <SelectValue placeholder="选择浏览器" />
              </SelectTrigger>
              <SelectContent>
                {([...installedBrowserOptions, creatorCenter.preference || "firefox"] as string[])
                  .filter((option, index, list) => list.indexOf(option) === index)
                  .map((option) => {
                    const firefoxInstalled = installedBrowsers.some((item) => item.kind === "firefox")
                    const disabled =
                      (option === "firefox" && !firefoxInstalled) ||
                      (option === "chromium" && !installedBrowsers.some((item) => item.kind === "chromium"))
                    return (
                      <SelectItem key={option} value={option} disabled={disabled}>
                        {browserOptionLabel(option)}
                        {option === "firefox" && !firefoxInstalled ? "（请先下载组件）" : ""}
                      </SelectItem>
                    )
                  })}
              </SelectContent>
            </Select>
            <span className="text-xs text-muted-foreground">
              默认 Firefox；可切换 Chromium 或固定到某组件。重新打开创作者中心后生效。
            </span>
          </div>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.35fr)_minmax(320px,1fr)]">
        <Card className="border-border/70 bg-card">
          <CardHeader>
            <CardTitle className="text-foreground">平台浏览器偏好</CardTitle>
            <CardDescription className="text-muted-foreground">
              这里是各平台的发布与登录用浏览器偏好，按平台独立选择；上面的「统一访问创作者中心的浏览器」是单独的全局浏览器，互不影响。
              只允许项目内嵌浏览器组件，本机安装的浏览器与 Chrome for Testing 已禁用。
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            {platformBrowserRows.map((platform) => (
              <div key={platform.key} className="rounded-xl border border-border/70 bg-card p-4">
                <div className="text-sm font-medium text-foreground">{platform.label}</div>
                <div className="mt-1 text-xs text-muted-foreground">{platform.description}</div>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-full border border-border/70 bg-card px-2 py-1 text-foreground/65">
                    当前生效：{effectiveBrowserLabel(platform.key)}
                  </span>
                  {/* 显式选择要么精确启动、要么报错，不会悄悄回退；不可用时直接说清楚 */}
                  {platformEffective[platform.key]?.error && (
                    <span
                      className="rounded-full border border-destructive/40 bg-destructive/10 px-2 py-1 text-destructive"
                      title={platformEffective[platform.key]?.error}
                    >
                      已设置 {browserOptionLabel(platformEffective[platform.key]?.preference || platformBrowserPreferences[platform.key])}
                      不可用：启动会报错（不会换成其他组件）
                    </span>
                  )}
                  {platformEffective[platform.key]?.source === "env" && (
                    <span
                      className="rounded-full border border-border/70 bg-card px-2 py-1 text-foreground/65"
                      title="设置文件里没有该平台，当前取自桌面端注入的环境变量"
                    >
                      来自桌面端环境变量
                    </span>
                  )}
                  {platformEffective[platform.key] && platformEffective[platform.key]?.explicit === false && (
                    <span
                      className="rounded-full border border-border/70 bg-card px-2 py-1 text-foreground/65"
                      title="该平台还没有单独设置，当前沿用上面的组件"
                    >
                      未设置（继承当前组件）
                    </span>
                  )}
                  {platformBrowserPreferences[platform.key] === "auto" && !platformEffective[platform.key]?.error && (
                    <span
                      className="rounded-full border border-border/70 bg-card px-2 py-1 text-foreground/65"
                      title="未固定引擎：沿用当前组件；引擎组件缺失时才回退到平台默认引擎"
                    >
                      自动（沿用当前组件）
                    </span>
                  )}
                </div>
                <div className="mt-4">
                  <Select
                    value={platformBrowserPreferences[platform.key]}
                    onValueChange={(value) =>
                      void setPlatformBrowserPreference(platform.key, value as PlatformBrowserChoice).finally(
                        () => void loadBrowserAvailability()
                      )
                    }
                    disabled={loading.setPlatformBrowser}
                  >
                    <SelectTrigger className="h-10 rounded-lg border-border/70 bg-card">
                      <SelectValue placeholder="选择浏览器" />
                    </SelectTrigger>
                    <SelectContent>
                      {([...installedBrowserOptions, platformBrowserPreferences[platform.key]] as string[])
                        .filter((option, index, list) => list.indexOf(option) === index)
                        .map((option) => {
                          // 已安装组件的可用性由后端校验（未安装的 id 会被 400 拒绝），这里不再额外禁用
                          // 与后端同一来源：已安装组件列表（PUT 也按它校验）
                          const firefoxInstalled = installedBrowsers.some((item) => item.kind === "firefox")
                          const disabled =
                            (option === "firefox" && !firefoxInstalled) ||
                            (option === "chromium" && !installedBrowsers.some((item) => item.kind === "chromium"))
                          return (
                            <SelectItem key={option} value={option} disabled={disabled}>
                              {browserOptionLabel(option)}
                              {option === "firefox" && !firefoxInstalled
                                ? "（请先下载组件）"
                                : ""}
                            </SelectItem>
                          )
                        })}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>

        <Card className="border-border/70 bg-card">
          <CardHeader>
            <CardTitle className="text-foreground">平台代理策略</CardTitle>
            <CardDescription className="text-muted-foreground">
              为不同平台分开指定是否走本机 VPN/全局代理。设为「直连」时浏览器会清掉本机 HTTP_PROXY/HTTPS_PROXY 并加 --no-proxy-server，避免抖音/小红书等访问走境外节点卡顿。
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            {platformProxyRows.map((platform) => (
              <div key={platform.key} className="rounded-xl border border-border/70 bg-card p-4">
                <div className="text-sm font-medium text-foreground">{platform.label}</div>
                <div className="mt-1 text-xs text-muted-foreground">{platform.description}</div>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-full border border-border/70 bg-card px-2 py-1 text-foreground/65">
                    已设置：{platformProxyLabels[platformProxyPreferences[platform.key]]}
                  </span>
                </div>
                <div className="mt-4">
                  <Select
                    value={platformProxyPreferences[platform.key]}
                    onValueChange={(value) =>
                      void setPlatformProxyPreference(platform.key, value as PlatformProxyChoice)
                    }
                    disabled={loading.setPlatformProxy || !isElectronApp}
                  >
                    <SelectTrigger className="h-10 rounded-lg border-border/70 bg-card">
                      <SelectValue placeholder="选择代理策略" />
                    </SelectTrigger>
                    <SelectContent>
                      {(["direct", "inherit"] as PlatformProxyChoice[]).map((option) => (
                        <SelectItem key={option} value={option}>
                          {platformProxyLabels[option]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>

        <PublicAccessCard />

        <RemoteDesktopSettingsCard />

      </div>
    </div>
  )

  const renderProcesses = () => (
    <div className="space-y-6">
      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <RotateCcw className="h-5 w-5 text-foreground/70" />
            常用控制
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            桌面版的前端、后端、Worker 和 PM2 重启入口统一放在这里。
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Button
            onClick={() =>
              openConfirm({
                title: "重启所有服务",
                description: "这会重启前端、后端和各个工作进程。打包模式下会走 PM2 的受管重启流程。",
                onConfirm: restartAll,
              })
            }
            disabled={loading.restartAll}
            className="w-full"
          >
            {loading.restartAll ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                重启中
              </>
            ) : (
              <>
                <RotateCcw className="mr-2 h-4 w-4" />
                重启所有服务
              </>
            )}
          </Button>

          <Button
            onClick={() =>
              openConfirm({
                title: "重启后端",
                description: "用于恢复本地 API 与登录链路。",
                onConfirm: restartBackend,
              })
            }
            disabled={loading.restartBackend}
            variant="secondary"
            className="w-full border-border/70 bg-card text-foreground hover:bg-accent/40"
          >
            {loading.restartBackend ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                重启中
              </>
            ) : (
              <>
                <RotateCcw className="mr-2 h-4 w-4" />
                重启后端
              </>
            )}
          </Button>

          <Button
            onClick={() =>
              openConfirm({
                title: "重启前端",
                description: "重新加载内置前端服务，但不会关闭桌面壳。",
                onConfirm: restartFrontend,
              })
            }
            disabled={loading.restartFrontend}
            variant="secondary"
            className="w-full border-border/70 bg-card text-foreground hover:bg-accent/40"
          >
            {loading.restartFrontend ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                重启中
              </>
            ) : (
              <>
                <RotateCcw className="mr-2 h-4 w-4" />
                重启前端
              </>
            )}
          </Button>

          <Button
            onClick={() =>
              openConfirm({
                title: "停止所有服务",
                description: "这会停止前端、后端、工作进程与 PM2 管理的受管服务。",
                onConfirm: stopAll,
                variant: "danger",
              })
            }
            disabled={loading.stopAll}
            variant="secondary"
            className="w-full border-border/70 bg-card text-foreground hover:bg-accent/40"
          >
            {loading.stopAll ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                停止中
              </>
            ) : (
              <>
                <Power className="mr-2 h-4 w-4" />
                停止所有服务
              </>
            )}
          </Button>
        </CardContent>
      </Card>
    </div>
  )

  const renderStorage = () => (
    <div className="space-y-6">
      <Card className="border-border/70 bg-transparent">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <Trash2 className="h-5 w-5 text-red-400" />
            三大数据中心全量删除
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            按业务域一键全量清空当前工作区的已采集/同步数据（仅删数据表，保留账号 Cookie、登录态与本地素材文件）。需输入 DELETE 二次确认。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <ActionRow
            icon={Landmark}
            label="全量删除官方创作者中心数据"
            description="清空创作者中心作品明细、日趋势、账号汇总、同步日志与商业接口快照。"
            onAction={() =>
              openConfirm({
                title: "全量删除官方创作者中心数据",
                description: "将清空当前工作区的全部官方创作者中心数据及商业快照，操作不可撤销。请输入 DELETE 确认。",
                requireInput: true,
                confirmText: "DELETE",
                onConfirm: clearOfficialData,
                variant: "danger",
              })
            }
            loading={loading.clearOfficialData}
          />

          <ActionRow
            icon={BarChart3}
            label="全量删除数据中心数据（视频 + 图文）"
            description="清空视频分析记录、历史趋势快照以及公众号图文文章与来源配置。"
            onAction={() =>
              openConfirm({
                title: "全量删除数据中心数据（视频 + 图文）",
                description: "将清空当前工作区数据中心的全部视频数据与图文数据，操作不可撤销（保留本地素材文件）。请输入 DELETE 确认。",
                requireInput: true,
                confirmText: "DELETE",
                onConfirm: clearAnalyticsData,
                variant: "danger",
              })
            }
            loading={loading.clearAnalyticsData}
          />

          {isModuleVisible("sentiment") && (
            <ActionRow
              icon={ShieldAlert}
              label="全量删除舆情数据"
              description="清空舆情明细、评论区深挖记录、回收站、巡检计划与监控主题。"
              onAction={() =>
                openConfirm({
                  title: "全量删除舆情数据",
                  description: "将清空当前工作区的全部舆情数据与监控主题，操作不可撤销。请输入 DELETE 确认。",
                  requireInput: true,
                  confirmText: "DELETE",
                  onConfirm: clearSentimentData,
                  variant: "danger",
                })
              }
              loading={loading.clearSentimentData}
            />
          )}

          <ActionRow
            icon={Trash2}
            label="清空采集记录"
            description="清空所有采集运行日志、同步记录与商业查询快照（保留已采集作品与账号登录态）。"
            onAction={() =>
              openConfirm({
                title: "清空采集记录",
                description: "将清空当前工作区的全部采集日志、同步历史与商业快照，操作不可撤销。请输入 DELETE 确认。",
                requireInput: true,
                confirmText: "DELETE",
                onConfirm: () => runSystemCleanup("collectHistory", "/api/v1/system/clear-collect-history", "采集记录已清空"),
                variant: "danger",
              })
            }
            loading={Boolean(extraCleanLoading.collectHistory)}
          />

          <ActionRow
            icon={Database}
            label="一键清空全部已采集数据"
            description={isModuleVisible("sentiment")
              ? "一次性清空官方数据中台、数据中心（视频/图文）与舆情控制中台的全部数据（保留登录态与本地素材）。"
              : "一次性清空官方数据中台与数据中心（视频/图文）的全部数据（保留登录态与本地素材）。"}
            onAction={() =>
              openConfirm({
                title: "一键清空全部已采集数据",
                description: "将清空当前工作区全部三大数据中心的已采集数据与记录，操作不可撤销。请输入 DELETE 确认。",
                requireInput: true,
                confirmText: "DELETE",
                onConfirm: () => runSystemCleanup("allCollected", "/api/v1/system/clear-all-collected-data", "全部已采集数据已清空"),
                variant: "danger",
              })
            }
            loading={Boolean(extraCleanLoading.allCollected)}
          />

          <ActionRow
            icon={Cookie}
            label="清空账号数据（统计汇总与商业登录态）"
            description="清空官方账号统计、日趋势汇总及商业平台（蒲公英/星图/巨量/花火）登录态；保留主发布账号 Cookie。"
            onAction={() =>
              openConfirm({
                title: "清空账号数据",
                description: "将清空当前工作区的账号统计数据与商业平台扫码登录态，操作不可撤销。请输入 DELETE 确认。",
                requireInput: true,
                confirmText: "DELETE",
                onConfirm: () => runSystemCleanup("accountData", "/api/v1/system/clear-account-data", "账号数据已清空"),
                variant: "danger",
              })
            }
            loading={Boolean(extraCleanLoading.accountData)}
          />
        </CardContent>
      </Card>

      <DataCleanupCard />
      <Card className="border-border/70 bg-transparent">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <Database className="h-5 w-5 text-foreground/70" />
            清理项
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            所有删除操作统一通过确认弹窗执行，避免误触。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <ActionRow
            icon={HardDrive}
            label="清理素材"
            description="删除本地素材文件和对应记录。"
            onAction={() =>
              openConfirm({
                title: "清理素材",
                description: "这会删除本地素材文件及其记录，操作不可撤销。",
                onConfirm: clearMaterials,
                variant: "danger",
              })
            }
            loading={loading.clearMaterials}
          />

          <ActionRow
            icon={Cookie}
            label="清理账号与 Cookie"
            description="删除本地登录状态，之后需要重新登录或重新绑定。"
            onAction={() =>
              openConfirm({
                title: "清理账号与 Cookie",
                description: "这会删除本地账号、Cookie 和登录令牌。",
                onConfirm: clearAccounts,
                variant: "danger",
              })
            }
            loading={loading.clearAccounts}
          />

          <ActionRow
            icon={Trash2}
            label="清理浏览器数据"
            description="删除内置浏览器缓存、历史记录和临时文件。"
            onAction={() =>
              openConfirm({
                title: "清理浏览器数据",
                description: "这会清空 Electron 浏览器缓存及相关临时文件。",
                onConfirm: clearBrowser,
                variant: "danger",
              })
            }
            loading={loading.clearBrowser}
          />

          <ActionRow
            icon={Database}
            label="清理全部缓存"
            description="清空应用缓存、临时目录和 API 缓存。"
            onAction={() =>
              openConfirm({
                title: "清理全部缓存",
                description: "这会清除应用缓存和临时文件，适合在异常状态后做一次冷启动。",
                onConfirm: clearCache,
                variant: "danger",
              })
            }
            loading={loading.clearCache}
          />

          <ActionRow
            icon={Video}
            label="清理视频数据"
            description="删除本地视频文件、分析结果与历史记录。"
            onAction={() =>
              openConfirm({
                title: "清理视频数据",
                description: "这会删除本地视频文件与分析产物，操作不可撤销。",
                onConfirm: clearVideoData,
                variant: "danger",
              })
            }
            loading={loading.clearVideoData}
          />

          <ActionRow
            icon={BarChart3}
            label="清理分析缓存"
            description="按平台或时间范围删除视频分析缓存（连带历史趋势快照）。留空天数则删除所选平台全部缓存。"
            onAction={() =>
              openConfirm({
                title: "清理分析缓存",
                description: analyticsCleanDays
                  ? `将删除${analyticsCleanPlatform === "all" ? "所有平台" : "所选平台"}最近 ${analyticsCleanDays} 天之前的分析缓存，操作不可撤销。`
                  : `将删除${analyticsCleanPlatform === "all" ? "所有平台" : "所选平台"}的全部分析缓存，操作不可撤销。`,
                onConfirm: cleanAnalyticsCache,
                variant: "danger",
              })
            }
            loading={analyticsCleanLoading}
          >
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Select value={analyticsCleanPlatform} onValueChange={setAnalyticsCleanPlatform}>
                <SelectTrigger className="h-8 w-36 rounded-lg border-border/70 bg-card text-xs">
                  <SelectValue placeholder="选择具体平台" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="douyin">抖音</SelectItem>
                  <SelectItem value="bilibili">B站</SelectItem>
                  <SelectItem value="kuaishou">快手</SelectItem>
                  <SelectItem value="xiaohongshu">小红书</SelectItem>
                  <SelectItem value="channels">视频号</SelectItem>
                </SelectContent>
              </Select>
              <Input
                type="number"
                min={1}
                placeholder="天数（留空=全部）"
                value={analyticsCleanDays}
                onChange={(e) => setAnalyticsCleanDays(e.target.value)}
                className="h-8 w-44 rounded-lg border-border/70 bg-card text-xs"
              />
            </div>
          </ActionRow>


        </CardContent>
      </Card>
    </div>
  )

  const renderSafety = () => (
    <div className="space-y-6">
      <Card className="border-border/70 bg-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-foreground">
            <AlertTriangle className="h-5 w-5 text-foreground/70" />
            诊断与恢复
          </CardTitle>
          <CardDescription className="text-muted-foreground">
            自检、日志导出和强制停止保留原有行为，只是从长页里单独分出来。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap gap-3">
            <Button
              onClick={async () => {
                try {
                  await runSelfCheck()
                } catch (error: unknown) {
                  toast({
                    title: "自检失败",
                    description: getErrorMessage(error),
                    variant: "destructive",
                  })
                }
              }}
              disabled={loading.runSelfCheck}
              variant="secondary"
              className="border-border/70 bg-card text-foreground hover:bg-accent/40"
            >
              {loading.runSelfCheck ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  检查中
                </>
              ) : (
                <>
                  <Activity className="mr-2 h-4 w-4" />
                  运行自检
                </>
              )}
            </Button>

            <Button
              onClick={async () => {
                try {
                  await exportLogs()
                } catch (error: unknown) {
                  toast({
                    title: "导出失败",
                    description: getErrorMessage(error),
                    variant: "destructive",
                  })
                }
              }}
              disabled={loading.exportLogs}
              variant="secondary"
              className="border-border/70 bg-card text-foreground hover:bg-accent/40"
            >
              {loading.exportLogs ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  导出中
                </>
              ) : (
                <>
                  <Download className="mr-2 h-4 w-4" />
                  导出日志
                </>
              )}
            </Button>

            <Button
              onClick={() =>
                openConfirm({
                  title: "强制停止相关进程",
                  description: "这会立即终止本地运行时进程。输入 CONFIRM 继续。",
                  requireInput: true,
                  confirmText: "CONFIRM",
                  onConfirm: forceKillProcesses,
                  variant: "danger",
                })
              }
              disabled={loading.forceKill}
              variant="secondary"
              className="border-border/70 bg-card text-foreground hover:bg-accent/40"
            >
              {loading.forceKill ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  停止中
                </>
              ) : (
                <>
                  <Power className="mr-2 h-4 w-4" />
                  强制停止进程
                </>
              )}
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  )

  const renderApiKeys = () => (
    <div className="space-y-6">
      <div className="rounded-xl border border-dashed border-border/70 bg-card/20 px-4 py-3 text-xs leading-5 text-muted-foreground">
        配置第三方数据采集接口的认证信息，用于快手、小红书、视频号、微博、公众号（wechat_mp）等平台的作品数据回收，以及官方数据中台（巨量算数 / 星图 / 小红书蒲公英 / B站花火）查询。密钥存入模型配置表（service_type=tikhub）。
      </div>
      <TikHubApiKeyCard />
    </div>
  )

  const renderActiveSection = () => {
    switch (activeSection) {
      case "models":
        return renderModels()
      case "browsers":
        return renderBrowsers()
      case "processes":
        return renderProcesses()
      case "storage":
        return renderStorage()
      case "safety":
        return renderSafety()
      case "apikeys":
        return renderApiKeys()
      case "overview":
      default:
        return renderOverview()
    }
  }

  return (
        <div className="mx-auto max-w-[1440px] space-y-5 px-4 py-4 md:px-6 md:py-5">
      <div className="mx-auto max-w-7xl">
        <SectionSwitcher activeSection={activeSection} onSelect={setActiveSection} />
      </div>

      <div className="mx-auto max-w-7xl space-y-6">
        <div className="min-w-0">{renderActiveSection()}</div>
      </div>

      <div className="pointer-events-none sticky bottom-5 z-20 mx-auto flex max-w-7xl justify-end">
        <Button
          onClick={() => void refreshStatus()}
          disabled={loading.refreshStatus}
          variant="secondary"
          className="pointer-events-auto border-border/70 bg-card text-foreground shadow-[0_0_0_1px_rgba(255,255,255,0.06)] hover:bg-accent/40"
        >
          {loading.refreshStatus ? (
            <>
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              刷新中
            </>
          ) : (
            <>
              <RefreshCw className="mr-2 h-4 w-4" />
              刷新状态
            </>
          )}
        </Button>
      </div>

      <ConfirmModal
        open={confirmModal.open}
        title={confirmModal.title}
        description={confirmModal.description}
        confirmText={confirmModal.confirmText}
        requireInput={confirmModal.requireInput}
        variant={confirmModal.variant}
        onConfirm={handleConfirm}
        onCancel={() => setConfirmModal((prev) => ({ ...prev, open: false }))}
      />
    </div>
  )
}
