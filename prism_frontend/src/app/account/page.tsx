"use client"

import { Suspense, startTransition, useCallback, useEffect, useMemo, useRef, useState } from "react"
import NextImage from "next/image"
import { useSearchParams } from "next/navigation"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ExternalLink, KeyRound, Loader2, Plus, QrCode, RefreshCcw, MonitorSmartphone, Search, RotateCcw } from "lucide-react"

import { AccountEnvironmentSheet } from "@/components/account-environment-sheet"
import { TwitterBindPanel } from "@/components/account/twitter-bind-panel"
import { LoginIdentityQr } from "@/components/account/login-identity-qr"
import { RemoteLoginView } from "@/components/account/remote-login-view"
import { WeiboQrcodeLogin } from "@/components/account/weibo-qrcode-login"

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
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { useToast } from "@/components/ui/use-toast"
import { DataTable } from "@/components/ui/data-table"
import { backendBaseUrl } from "@/lib/env"
import { formatBeijingDateTime } from "@/lib/time"
import { type Account, type PlatformKey } from "@/lib/mock-data"
import { WechatMpLogin } from "./wechat-mp-login"
import { type ColumnDef } from "@tanstack/react-table"
import { Progress } from "@/components/ui/progress"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import { PageHeader, PageSection } from "@/components/layout/page-scaffold"
import { useVisiblePlatforms } from "@/hooks/use-visible-platforms"

const platformTabs: { label: string; value: PlatformKey }[] = [
  { label: "全部", value: "all" },
  { label: "快手", value: "kuaishou" },
  { label: "抖音", value: "douyin" },
  { label: "视频号", value: "channels" },
  { label: "小红书", value: "xiaohongshu" },
  { label: "B站", value: "bilibili" },
  { label: "TikTok", value: "tiktok" },
  { label: "YouTube", value: "youtube" },
  { label: "推特", value: "twitter" },
  { label: "微博", value: "weibo" },
]

const platformLabelMap: Record<PlatformKey, string> = {
  all: "全部",
  kuaishou: "快手",
  douyin: "抖音",
  channels: "视频号",
  xiaohongshu: "小红书",
  bilibili: "B站",
  tiktok: "TikTok",
  youtube: "YouTube",
  twitter: "推特",
  weibo: "微博",
}

function describeApiError(value: unknown): string {
  if (typeof value === "string" && value.trim()) return value
  if (value && typeof value === "object") {
    const detail = value as { error?: unknown; message?: unknown; worker?: { error?: unknown } }
    if (typeof detail.error === "string" && detail.error.trim()) return detail.error
    if (typeof detail.message === "string" && detail.message.trim()) return detail.message
    if (typeof detail.worker?.error === "string" && detail.worker.error.trim()) return detail.worker.error
  }
  return "二维码获取失败，请重试"
}

export default function AccountPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-2xl border border-border/70 bg-card p-6 text-sm text-muted-foreground">加载账户页...</div>
      }
    >
      <AccountPageContent />
    </Suspense>
  )
}

const platformTypeMap: Record<PlatformKey, string> = {
  all: "3",
  kuaishou: "4",
  douyin: "3",
  channels: "2",
  xiaohongshu: "1",
  bilibili: "5",
  tiktok: "6",
  youtube: "7",
  twitter: "9",
  weibo: "10",
}

const statusMap: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  正常: { label: "正常", variant: "secondary" },
  valid: { label: "正常", variant: "secondary" },
  异常: { label: "异常", variant: "destructive" },
  expired: { label: "失效", variant: "destructive" },
  error: { label: "错误", variant: "destructive" },
  待激活: { label: "待激活", variant: "default" },
  pending: { label: "待激活", variant: "default" },
}

const loginStatusMap: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "outline" }> = {
  logged_in: { label: "在线", variant: "secondary" },
  session_expired: { label: "掉线", variant: "destructive" },
  skipped: { label: "-", variant: "outline" },
  unknown: { label: "未检测", variant: "outline" },
}

loginStatusMap.error = { label: "检测失败", variant: "destructive" }

interface AccountFormState {
  id?: string
  name: string
  platform: PlatformKey
  userId?: string
  // 编辑已有账号时：改的是账号名还是备注（新增账号不使用这两个字段）
  editTarget: "name" | "note"
  note: string
}

interface LoginStatusDetail {
  account_id?: string
  login_status?: string
}

// 检测请求本身失败（后端/Worker 未启动等）时的提示文案；此时不改动任何账号状态
function describeCheckError(e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e)
  if (/Failed to fetch|NetworkError|ECONNREFUSED|503|502|无法连接/i.test(msg)) {
    return "后端服务未启动或无法连接（Automation Worker :7001），账号状态未更新"
  }
  return `${msg}（账号状态未更新）`
}

function AccountPageContent() {
  const searchParams = useSearchParams()
  const queryClient = useQueryClient()
  const { isVisible } = useVisiblePlatforms()
  const visiblePlatformTabs = useMemo(
    () => platformTabs.filter((tab) => tab.value === "all" || isVisible(tab.value)),
    [isVisible]
  )
  const visiblePlatformOptions = useMemo(
    () =>
      (["kuaishou", "douyin", "channels", "xiaohongshu", "bilibili", "tiktok", "youtube", "twitter", "weibo"] as PlatformKey[]).filter(
        (key) => isVisible(key)
      ),
    [isVisible]
  )
  const { data: accountResponse, isLoading, isFetching, refetch, error } = useQuery({
    queryKey: ["accounts"],
    queryFn: async () => {
      const response = await fetch("/api/v1/accounts?limit=1000", { cache: "no-store" })
      if (!response.ok) throw new Error(`账号接口请求失败：${response.status}`)
      const payload = await response.json()
      const items = Array.isArray(payload?.items)
        ? payload.items
        : Array.isArray(payload?.data)
          ? payload.data
          : []
      return {
        data: items.map((item: Record<string, unknown>) => {
          // 后端 /api/v1/accounts 返回 last_checked 而非 boundAt；
          // 这里回填 boundAt，避免「绑定时间」列显示为 "-"（与旧 /api/accounts 路由行为一致）
          const lastChecked =
            typeof item.last_checked === "string" || typeof item.last_checked === "number"
              ? (item.last_checked as string | number)
              : null
          return {
            ...item,
            id: String(item.id ?? item.account_id ?? ""),
            boundAt: formatBeijingDateTime(lastChecked ?? Date.now()),
          }
        }),
      }
    },
    refetchInterval: 10000,
  })

  useEffect(() => {
    if (error) console.error("API Error:", error)
  }, [accountResponse, error])

  const [accounts, setAccounts] = useState<Account[]>([])
  const [keyword, setKeyword] = useState("")
  const [addingWechatMp, setAddingWechatMp] = useState(false)
  const [activeTab, setActiveTab] = useState<PlatformKey>("all")
  const [isSyncing, setIsSyncing] = useState(false)
  const [isStatusChecking, setIsStatusChecking] = useState(false)
  // 编辑弹窗「还原账号名」进行中
  const [restoringName, setRestoringName] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [showCookieImport, setShowCookieImport] = useState(false)
  const [cookieImportOpen, setCookieImportOpen] = useState(false)
  const [cookieImportPlatform, setCookieImportPlatform] = useState("douyin")
  const [cookieImportName, setCookieImportName] = useState("")
  const [cookieImportRemark, setCookieImportRemark] = useState("")
  const [cookieImportText, setCookieImportText] = useState("")
  const [cookieImporting, setCookieImporting] = useState(false)

  useEffect(() => {
    const syncFlag = () => {
      try {
        setShowCookieImport(window.localStorage.getItem("prism.account.showCookieImport") === "1")
      } catch {
        setShowCookieImport(false)
      }
    }
    syncFlag()
    window.addEventListener("storage", syncFlag)
    window.addEventListener("prism:cookie-import-toggle", syncFlag)
    return () => {
      window.removeEventListener("storage", syncFlag)
      window.removeEventListener("prism:cookie-import-toggle", syncFlag)
    }
  }, [])
  const [envSheet, setEnvSheet] = useState<{ open: boolean; account: Account | null }>({ open: false, account: null })
  const [formState, setFormState] = useState<AccountFormState>({ name: "", platform: "kuaishou", editTarget: "name", note: "" })
  // 新绑定账号在本次弹窗会话内的稳定 ID（用于短信/Cookie 导入等需要 account_id 的路径）
  const [bindAccountId, setBindAccountId] = useState<string>(`account_${Date.now()}`)
  // TikTok/YouTube/微博不支持扫码，走浏览器登录 / 从本机 Chrome 导入
  const isQrPlatform = formState.platform !== "tiktok" && formState.platform !== "youtube" && formState.platform !== "twitter" && formState.platform !== "weibo"
  const [bindingStatus, setBindingStatus] = useState<"idle" | "pending" | "code" | "logging_in" | "browser" | "success" | "error">("idle")
  const [qrImage, setQrImage] = useState<string | null>(null)
  // 风控/人工验证提示（扫码轮询返回 risk_control 时展示；验证完成后清空）
  const [riskNotice, setRiskNotice] = useState<string | null>(null)
  const [smsVerification, setSmsVerification] = useState<{ stage: "choose" | "code" | "secondary" | "account_selection" | "platform_verification"; accounts?: { account_id: string; name: string; avatar: string }[]; phone: string; resend_after: number; error: string } | null>(null)
  const [smsCode, setSmsCode] = useState("")
  const [smsBusy, setSmsBusy] = useState(false)
  const identityStageSeenRef = useRef(false)
  const [platformVerificationOpen, setPlatformVerificationOpen] = useState(false)
  const [smsMessage, setSmsMessage] = useState("")
  const [loginMode, setLoginMode] = useState<"qrcode" | "sms">("qrcode")
  // 微博新增「扫码登录」入口：默认扫码，可切回原有的本机浏览器登录；其它平台不受影响
  const [weiboLoginMode, setWeiboLoginMode] = useState<"qrcode" | "browser">("qrcode")
  const isWeiboQrLogin = formState.platform === "weibo" && weiboLoginMode === "qrcode"
  const usesQrFlow = isQrPlatform || isWeiboQrLogin
  const [loginRole, setLoginRole] = useState<"creator" | "mcn">("creator")
  const [loginPhone, setLoginPhone] = useState("")
  const supportsSmsLogin = ["douyin", "kuaishou", "xiaohongshu", "bilibili"].includes(formState.platform)
  const isSmsLogin = loginMode === "sms" && supportsSmsLogin
  const isSmsPhoneValid = /^1[0-9]{10}$/.test(loginPhone)
  const [youtubeChannelInput, setYoutubeChannelInput] = useState("")
  const [youtubeResolved, setYoutubeResolved] = useState<{ channel_id: string; name?: string; original_name?: string; avatar?: string } | null>(null)
  const [youtubeResolving, setYoutubeResolving] = useState(false)
  const { toast } = useToast()

  const handleCookieImport = useCallback(async () => {
    const text = cookieImportText.trim()
    if (!text) {
      toast({ title: "请粘贴 Cookie 内容", variant: "destructive" })
      return
    }
    setCookieImporting(true)
    try {
      const response = await fetch("/api/v1/accounts/import-cookie", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          platform: cookieImportPlatform,
          cookie_text: text,
          name: cookieImportName.trim(),
          remark: cookieImportRemark.trim(),
        }),
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok) {
        throw new Error(typeof payload?.detail === "string" ? payload.detail : `导入失败（${response.status}）`)
      }
      toast({
        title: "导入成功",
        description: payload?.message || "账号已添加到当前工作空间",
      })
      setCookieImportText("")
      setCookieImportName("")
      setCookieImportRemark("")
      setCookieImportOpen(false)
      await queryClient.invalidateQueries({ queryKey: ["accounts"] })
      void refetch()
    } catch (err) {
      toast({
        title: "导入 Cookie 失败",
        description: err instanceof Error ? err.message : "请检查 Cookie 格式后重试",
        variant: "destructive",
      })
    } finally {
      setCookieImporting(false)
    }
  }, [cookieImportName, cookieImportPlatform, cookieImportRemark, cookieImportText, queryClient, refetch, toast])
  const keywordInputRef = useRef<HTMLInputElement | null>(null)
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const pollTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const activeSessionRef = useRef<string | null>(null)
  const loginAccountIdRef = useRef<string | null>(null)
  const selectedLoginAccountRef = useRef<{ account_id: string; name: string; avatar: string } | null>(null)
  const smsLoginStartedRef = useRef<number | null>(null)
  const smsActionRef = useRef<object | null>(null)
  const smsRevisionRef = useRef(0)

  const stopPolling = useCallback((preserveSession = false) => {
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current)
      pollIntervalRef.current = null
    }
    if (pollTimeoutRef.current) {
      clearTimeout(pollTimeoutRef.current)
      pollTimeoutRef.current = null
    }
    if (!preserveSession) {
      activeSessionRef.current = null
      smsActionRef.current = null
      smsRevisionRef.current++
      setSmsBusy(false)
      sessionStorage.removeItem("prism-active-login")
    }
    smsLoginStartedRef.current = null
    setSmsVerification(null)
    setSmsCode("")
    setSmsMessage("")
  }, [])

  const handleSmsAction = async (action: "request" | "resend" | "submit" | "select_account", accountChoice?: string) => {
    const sessionId = activeSessionRef.current
    if (!sessionId || smsActionRef.current) return
    const operation = {}
    smsActionRef.current = operation
    smsRevisionRef.current++
    if (action === "select_account" && formState.platform !== "channels") {
      selectedLoginAccountRef.current = smsVerification?.accounts?.find(account => account.account_id === accountChoice) || null
      const saved = sessionStorage.getItem("prism-active-login")
      if (saved) {
        try { sessionStorage.setItem("prism-active-login", JSON.stringify({ ...JSON.parse(saved), selected: selectedLoginAccountRef.current })) } catch { /* A live session still retains its in-memory profile. */ }
      }
    }
    setSmsBusy(true)
    setSmsMessage("")
    if (action === "submit" || action === "select_account") {
      smsLoginStartedRef.current = Date.now()
      setBindingStatus("logging_in")
    }
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/auth/qrcode/sms`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, action, ...(action === "submit" ? { code: smsCode } : {}), ...(action === "select_account" ? { account_choice: accountChoice } : {}) }),
      })
      const result = await response.json().catch(() => null)
      if (activeSessionRef.current !== sessionId) return
      if (!result || typeof result !== "object") throw new Error("登录服务暂不可用，短信操作结果未确认。请先查看手机或登录窗口，系统不会自动重发。")
      if (!response.ok || !result.success) throw new Error(describeApiError(result.detail || result.error || "短信验证失败"))
      if ((action === "request" || action === "resend") && result.verification) {
        setSmsVerification(result.verification)
      }
      setSmsMessage(result.message)
      if (action === "submit") setSmsCode("")
    } catch (error) {
      if (activeSessionRef.current === sessionId) {
        setSmsMessage(error instanceof TypeError ? "登录服务连接中断，短信操作结果未确认。请先查看手机或登录窗口。" : error instanceof Error ? error.message : "短信验证失败，请查看登录窗口")
        if (action === "submit" || action === "select_account") {
          smsLoginStartedRef.current = null
          setBindingStatus("code")
        }
      }
    } finally {
      if (smsActionRef.current === operation) {
        smsActionRef.current = null
        setSmsBusy(false)
      }
    }
  }

  // 取消二维码登录：停止轮询，并通知后端注销登录会话（停止 Worker 端的浏览器进程）
  const cancelBinding = useCallback(async () => {
    const sid = activeSessionRef.current
    stopPolling() // 注意：会清空 activeSessionRef，所以先取 sid
    if (sid) {
      try {
        await fetch(`${backendBaseUrl}/api/v1/auth/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" })
      } catch (err) {
        console.error("Cancel login session failed", err)
      }
    }
    setBindingStatus("idle")
    setQrImage(null)
    setRiskNotice(null)
  }, [stopPolling])


  useEffect(() => {
    if (!accountResponse?.data || !Array.isArray(accountResponse.data)) return
    startTransition(() => {
      setAccounts(accountResponse.data)
    })
  }, [accountResponse])

  useEffect(() => {
    const platformParam = searchParams.get("platform") as PlatformKey | null
    if (platformParam && platformTabs.some((tab) => tab.value === platformParam)) {
      setActiveTab(platformParam)
    }
    const q = searchParams.get("q")
    if (q) {
      setKeyword(q)
    }
    if (searchParams.get("focus") === "search") {
      keywordInputRef.current?.focus()
    }
  }, [searchParams])

  // 平台被隐藏后：活动 tab / 默认选中平台回退到可见平台
  const visiblePlatformKeyList = visiblePlatformOptions
  useEffect(() => {
    if (activeTab !== "all" && !isVisible(activeTab)) {
      setActiveTab("all")
    }
    if (dialogOpen && !formState.id && !isVisible(formState.platform)) {
      const fallback = visiblePlatformKeyList[0]
      if (fallback) setFormState((prev) => ({ ...prev, platform: fallback }))
    }
  }, [dialogOpen, activeTab, formState.id, formState.platform, isVisible, visiblePlatformKeyList])

  const filteredAccounts = useMemo(() => {
    return accounts.filter((account) => {
      const matchTab = activeTab === "all" || account.platform === activeTab
      const matchKeyword =
        !keyword ||
        account.name.toLowerCase().includes(keyword.toLowerCase()) ||
        account.id.toLowerCase().includes(keyword.toLowerCase())
      return matchTab && matchKeyword
    })
  }, [accounts, activeTab, keyword])

  // 只应用后端真实返回的检测结果；请求失败或未返回的账号保持原状态，不擅自改成「检测失败」
  const applyLoginStatusDetails = useCallback((details: LoginStatusDetail[] | undefined) => {
    const list = Array.isArray(details) ? details : []
    const detailMap = new Map(
      list
        .filter((item) => item?.account_id && item?.login_status)
        .map((item) => [String(item.account_id), String(item.login_status)])
    )

    if (detailMap.size === 0) return

    startTransition(() => {
      setAccounts((current) =>
        current.map((account) => {
          const nextLoginStatus = detailMap.get(account.id)
          return nextLoginStatus
            ? ({ ...account, login_status: nextLoginStatus } as Account)
            : account
        })
      )
    })
  }, [])

  // 检测结果汇总提醒：掉线 / 检测失败都要明确提示
  const notifyLoginCheckResult = useCallback((details: LoginStatusDetail[] | undefined) => {
    const list = Array.isArray(details) ? details : []
    const nameOf = (id: string) => accounts.find((a) => a.id === id)?.name || id
    const expired = list.filter((d) => d.login_status === "session_expired").map((d) => nameOf(String(d.account_id)))
    const failed = list.filter((d) => d.login_status === "error").map((d) => nameOf(String(d.account_id)))
    if (expired.length) {
      toast({ variant: "destructive", title: `${expired.length} 个账号已掉线`, description: `${expired.join("、")}，请重新登录` })
      if (typeof window !== "undefined" && "Notification" in window) {
        const send = () => new Notification("Prism 账号掉线提醒", { body: `${expired.join("、")} 已掉线，请重新登录` })
        if (Notification.permission === "granted") send()
        else if (Notification.permission !== "denied") Notification.requestPermission().then((p) => { if (p === "granted") send() })
      }
    }
    if (failed.length) {
      toast({ variant: "destructive", title: `${failed.length} 个账号检测失败`, description: `${failed.join("、")}，请稍后重试或重新登录` })
    }
    if (!expired.length && !failed.length) {
      toast({ variant: "success", title: "检测完成", description: "所检测账号均在线" })
    }
  }, [accounts, toast])

  const resetDialogState = () => {
    setFormState({ id: undefined, name: "", platform: "kuaishou", userId: undefined, editTarget: "name", note: "" })
    setBindAccountId(`account_${Date.now()}`)
    setBindingStatus("idle")
    setQrImage(null)
    setRiskNotice(null)
    setYoutubeChannelInput("")
    setYoutubeResolved(null)
    setYoutubeResolving(false)
  }

  const openEditDialog = (account: Account) => {
    const note = (account as any).note
    setFormState({
      id: account.id,
      // 账号：列表里展示的就是「自定义名 / 平台原始名」，不做 note 兜底（旧版把 note 当账号名，导致保存时把备注写成账号名）
      name: account.original_name || account.name,
      platform: account.platform,
      userId: (account as any).user_id || "",
      editTarget: "name",
      note: !note || note === "\u002d" || String(note).startsWith("account_") ? "" : String(note),
    })
    setBindingStatus("success")
    setDialogOpen(true)
  }

  const startBinding = async () => {
    if (isSmsLogin && !isSmsPhoneValid) {
      toast({ variant: "destructive", title: "手机号格式不正确", description: "请输入 11 位中国大陆手机号。" })
      return
    }
    if (loginMode === "qrcode" && activeSessionRef.current && loginAccountIdRef.current) {
      const sessionId = activeSessionRef.current
      stopPolling(true)
      setBindingStatus("pending")
      await startApiLogin(loginAccountIdRef.current, sessionId)
      return
    }
    await cancelBinding()
    if (formState.platform === "twitter") return  // 推特走专用绑定面板（TwitterBindPanel）
    if (formState.platform === "weibo") {
      if (weiboLoginMode === "browser") {
        // 微博浏览器手动登录（也可从本机 Chrome 导入）
        setBindingStatus("pending")
        await startBrowserLogin("browser")
        return
      }
      // 微博扫码登录：取码 / 轮询 / 入库由 WeiboQrcodeLogin 组件负责，这里只切到二维码视图
      setBindingStatus("code")
      setQrImage(null)
      setRiskNotice(null)
      return
    }
    if (formState.platform === "tiktok" || formState.platform === "youtube") {
      setBindingStatus("pending")
      await startApiLogin(formState.name || bindAccountId)
      return
    }
    setBindingStatus("pending")
    setQrImage(null)
    setRiskNotice(null)

    const currentLoginId = formState.name || bindAccountId

    if (loginMode === "sms" && supportsSmsLogin) {
      await startApiLogin(currentLoginId)
      return
    }

    try {
      // Step 1: 查询最佳登录方式
      const platformMap: Record<PlatformKey, string> = {
        all: "douyin",
        kuaishou: "kuaishou",
        douyin: "douyin",
        channels: "tencent",
        xiaohongshu: "xiaohongshu",
        bilibili: "bilibili",
        tiktok: "tiktok",
        youtube: "youtube",
        twitter: "twitter",
        weibo: "weibo",
      }

      const platform = platformMap[formState.platform]
      const unifiedUrl = `${backendBaseUrl}/api/v1/auth/login/unified?platform=${platform}&account_id=${encodeURIComponent(currentLoginId)}`

      const unifiedRes = await fetch(unifiedUrl)
      const unifiedData = await unifiedRes.json()

      await startApiLogin(currentLoginId)
    } catch (error) {
      console.error('Login initialization failed:', error)
      setBindingStatus("error")
      toast({
        variant: "destructive",
        title: "登录初始化失败",
        description: "二维码获取失败，请重试或联系管理员",
      })
    }
  }

  // 微博/TikTok/YouTube 浏览器登录：start 打开本机浏览器等待手动登录；import-chrome 导入本机 Chrome 已登录 Cookie
  const startBrowserLogin = async (mode: "browser" | "import-chrome" = "browser") => {
    const loginId = formState.name || `account_${Date.now()}`
    const browserPlatforms: PlatformKey[] = ["tiktok", "youtube", "weibo"]
    const platform = browserPlatforms.includes(formState.platform) ? formState.platform : "tiktok"
    try {
      setBindingStatus("pending")
      setQrImage(null)

      const endpoint = mode === "import-chrome" ? "import-chrome" : "start"
      const res = await fetch(
        `${backendBaseUrl}/api/v1/auth/login/browser/${endpoint}?platform=${platform}&account_id=${encodeURIComponent(loginId)}`,
        { method: "POST" }
      )
      let data: any = null
      let rawText = ""
      try {
        rawText = await res.text()
        data = rawText ? JSON.parse(rawText) : null
      } catch (err) {
        console.error("Failed to parse browser login response", err, rawText)
      }
      if (!res.ok || !data?.success || !data?.login_id) {
        throw new Error(describeApiError(
          data?.detail || data?.error || data?.message || rawText || `Status ${res.status}`
        ))
      }

      // 后端在本机运行时会弹出真实浏览器窗口；进入等待确认状态并轮询。
      const sessionId = data.login_id
      setBindingStatus("browser")

      stopPolling()
      activeSessionRef.current = sessionId
      pollIntervalRef.current = setInterval(async () => {
        try {
          if (activeSessionRef.current !== sessionId) return
          const statusRes = await fetch(
            `${backendBaseUrl}/api/v1/auth/login/browser/status?login_id=${sessionId}`
          )
          if (!statusRes.ok) {
            if (statusRes.status === 404) {
              stopPolling()
              setBindingStatus("error")
              return
            }
            throw new Error(`Status ${statusRes.status}`)
          }
          const statusData = await statusRes.json()
          if (activeSessionRef.current !== sessionId) return

          if (statusData.status === "success") {
            stopPolling()
            setBindingStatus("success")
            toast({
              variant: "success",
              title: mode === "import-chrome" ? "导入成功" : "登录成功",
              description: platform === "weibo"
                ? "微博账号已绑定；如数据回收提示缺少 uid，请在账号「编辑」里补填微博 uid。"
                : "账号已绑定并同步。",
            })
            await queryClient.invalidateQueries({ queryKey: ["accounts"] })
            await refetch()
            setTimeout(() => {
              setDialogOpen(false)
              setFormState({ id: "", name: "", platform: "kuaishou", userId: "", editTarget: "name", note: "" })
              setBindingStatus("idle")
            }, 500)
          } else if (statusData.status === "failed") {
            stopPolling()
            setBindingStatus("error")
            toast({
              variant: "destructive",
              title: "登录失败",
              description: statusData.message || "请重试",
            })
          }
        } catch (error) {
          console.error("Browser login poll error:", error)
        }
      }, 2500)
    } catch (error) {
      console.error("Browser login start error:", error)
      setBindingStatus("error")
      toast({
        variant: "destructive",
        title: "登录启动失败",
        description: error instanceof Error ? error.message : "请重试或联系管理员",
      })
    }
  }

  const handleResolveYoutubeChannel = async () => {
    const channel = youtubeChannelInput.trim()
    if (!channel) return
    setYoutubeResolving(true)
    setYoutubeResolved(null)
    try {
      const res = await fetch(`${backendBaseUrl}/api/v1/accounts/resolve/youtube-channel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok || !data?.success || !data?.data?.resolved) {
        throw new Error(data?.detail || data?.data?.reason || `解析失败（HTTP ${res.status}）`)
      }
      const info = data.data
      setYoutubeResolved(info)
      if (info.name && !formState.name) {
        setFormState((prev) => ({ ...prev, name: info.name }))
      }
      toast({ title: "频道解析成功", description: `${info.name || info.channel_id}（ID: ${info.channel_id}）` })
    } catch (error) {
      console.error("Resolve YouTube channel error:", error)
      toast({
        variant: "destructive",
        title: "频道解析失败",
        description: error instanceof Error ? error.message : "请检查频道名/链接后重试",
      })
    } finally {
      setYoutubeResolving(false)
    }
  }

  const resumeLoginPolling = (sessionId: string, initialVerification: typeof smsVerification = null, binding = { platform: formState.platform, mode: loginMode }) => {
      stopPolling()
      activeSessionRef.current = sessionId
      setBindingStatus("code")
      sessionStorage.removeItem("prism-active-browser")
      sessionStorage.setItem("prism-active-login", JSON.stringify({id: sessionId, platform: formState.platform, mode: loginMode, role: loginRole, selected: selectedLoginAccountRef.current, accountId: loginAccountIdRef.current || bindAccountId}))
      setSmsVerification(initialVerification)
      let pollInFlight = false
      pollIntervalRef.current = setInterval(async () => {
        if (pollInFlight || activeSessionRef.current !== sessionId || smsActionRef.current) return
        pollInFlight = true
        const pollStartedAt = Date.now()
        const smsRevision = smsRevisionRef.current
        try {
          if (activeSessionRef.current !== sessionId) return
          const statusRes = await fetch(`${backendBaseUrl}/api/v1/auth/qrcode/poll?session_id=${sessionId}`)
          if (activeSessionRef.current !== sessionId || smsRevision !== smsRevisionRef.current) return
          if (!statusRes.ok) {
            if (statusRes.status === 404 || (statusRes.status === 409 && binding.platform === "douyin" && binding.mode === "sms")) {
              stopPolling()
              setBindingStatus("error")
              return
            }
            throw new Error(`Status ${statusRes.status}`)
          }
          const statusData = await statusRes.json()
          if (activeSessionRef.current !== sessionId || smsRevision !== smsRevisionRef.current) return
          if (statusData.data?.verification) {
            setSmsVerification(statusData.data.verification)
            if (statusData.data.verification.stage === "platform_verification" && !identityStageSeenRef.current) {
              identityStageSeenRef.current = true
              setPlatformVerificationOpen(true)
            }
            if (["secondary", "account_selection", "platform_verification"].includes(statusData.data.verification.stage)) {
              smsLoginStartedRef.current = null
              setBindingStatus("code")
            }
          }
          const submitStarted = smsLoginStartedRef.current
          if (submitStarted !== null && pollStartedAt > submitStarted && (
            statusData.data?.verification?.error ||
            (pollStartedAt - submitStarted >= 15000 && statusData.data?.verification?.stage === "code")
          )) {
            if (!statusData.data?.verification?.error) setSmsMessage("平台尚未确认验证，请查看原登录窗口。系统未自动重复提交。")
            smsLoginStartedRef.current = null
            setBindingStatus("code")
          }
          if (statusData.status !== "risk_control") setRiskNotice(null)

          if (statusData.status === 'confirmed') {
            if (binding.platform === "douyin" && binding.mode === "sms" && statusData.data?.binding_saved !== true) {
              stopPolling()
              setBindingStatus("error")
              return
            }
            setBindingStatus("logging_in")
            setQrImage("")
            const selected = selectedLoginAccountRef.current
            if (selected) {
              const stored = sessionStorage.getItem("prism-active-login")
              const requestedId = stored ? JSON.parse(stored).accountId || bindAccountId : bindAccountId
              const latest = await refetch()
              const existing = latest.data?.data.find((account: Account) => account.id === requestedId || String((account as Account & { user_id?: string }).user_id || "") === selected.account_id)
              const targetId = existing?.id || requestedId
              const updates = {
                ...(!existing?.name || existing.name === targetId || existing.name === selected.account_id ? { name: selected.name, original_name: selected.name } : {}),
                ...(!existing?.avatar && selected.avatar ? { avatar: selected.avatar } : {}),
                ...(!(existing as Account & { user_id?: string } | undefined)?.user_id ? { user_id: selected.account_id } : {}),
              }
              const response = Object.keys(updates).length ? await fetch(`${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(targetId)}`, {
                method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(updates),
              }) : { ok: true }
              if (!response.ok) {
                toast({ variant: "destructive", title: "登录成功，账号资料同步失败", description: "已保留选中的账号资料，请刷新登录状态重试。" })
                return
              }
            }
            stopPolling()
            setRiskNotice(null)
            setBindingStatus("success")
            toast({
              variant: "success",
              title: "Scan confirmed",
              description: "Account linked. Syncing data...",
            })

            // Refresh account list right away.
            await queryClient.invalidateQueries({ queryKey: ["accounts"] })
            await refetch()

            setTimeout(() => {
              setDialogOpen(false)
              setFormState({ id: "", name: "", platform: "kuaishou", editTarget: "name", note: "" })
              setBindingStatus("idle")
              toast({
                variant: "success",
                title: "Account added",
                description: "Account info is synced.",
              })
            }, 500)
          } else if (statusData.status === 'scanned') {
            setBindingStatus("logging_in")
            setQrImage("")
          } else if (statusData.status === 'risk_control') {
            // 风控/验证码：不停止轮询，展示人工验证横幅并等待用户在前端远程画面完成
            setRiskNotice(statusData.message || "平台触发风控/验证码，请在下方远程验证画面中手动完成验证")
            setBindingStatus("code")
            setQrImage("")
            // 风控等待人工验证时不断刷新超时，避免 5 分钟到点被误杀
            armTimeout()
          } else if (statusData.status === 'expired') {
            stopPolling(true)
            setRiskNotice(null)
            setBindingStatus("error")
            toast({
              variant: "destructive",
              title: isSmsLogin ? "短信登录会话已过期" : "二维码已过期",
              description: isSmsLogin ? "请重新开始短信登录。" : "请重新获取二维码。",
            })
          } else if (statusData.status === 'failed') {
            stopPolling()
            setRiskNotice(null)
            setBindingStatus("error")
            toast({
              variant: "destructive",
              title: "Login failed",
              description: statusData.message || "Please retry.",
            })
          }
        } catch (error) {
          console.error('Poll error:', error)
        } finally {
          pollInFlight = false
        }
      }, 2000) // Poll every 2 seconds.

      // 5 minute timeout
      const armTimeout = () => {
        if (pollTimeoutRef.current) clearTimeout(pollTimeoutRef.current)
        pollTimeoutRef.current = setTimeout(() => {
          if (activeSessionRef.current !== sessionId) return
          stopPolling(true)
          setBindingStatus("error")
          setRiskNotice(null)
          toast({
            variant: "destructive",
            title: "登录超时",
            description: isSmsLogin ? "请重新开始短信登录。" : "请重新获取二维码。",
          })
        }, 300000)
      }
      armTimeout()
  }

  useEffect(() => {
    const saved = sessionStorage.getItem("prism-active-login")
    if (saved) {
      try {
        const session = JSON.parse(saved)
        if (typeof session.id === "string" && (session.mode === "sms" || (session.mode === "qrcode" && session.platform === "channels"))) {
          setLoginMode(session.mode === "sms" ? "sms" : "qrcode")
          setLoginRole(session.role === "mcn" ? "mcn" : "creator")
          selectedLoginAccountRef.current = session.selected || null
          if (session.accountId) { setBindAccountId(session.accountId); loginAccountIdRef.current = session.accountId }
          setFormState(previous => ({ ...previous, platform: session.platform }))
          setDialogOpen(true)
          resumeLoginPolling(session.id, null, { platform: session.platform, mode: session.mode })
          sessionStorage.setItem("prism-active-login", saved)
        }
      } catch { sessionStorage.removeItem("prism-active-login") }
    }
    return () => {
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current)
      if (pollTimeoutRef.current) clearTimeout(pollTimeoutRef.current)
      pollIntervalRef.current = null
      pollTimeoutRef.current = null
    }
    // Resume the existing browser session after a local layout reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const startApiLogin = async (loginId: string, refreshSessionId?: string) => {
    loginAccountIdRef.current = loginId
    selectedLoginAccountRef.current = null
    identityStageSeenRef.current = false
    setPlatformVerificationOpen(false)
    try {
      // Step 1: 生成二维码
      const platformMap: Record<PlatformKey, string> = {
        all: "douyin",
        kuaishou: "kuaishou",
        douyin: "douyin",
        channels: "tencent",
        xiaohongshu: "xiaohongshu",
        bilibili: "bilibili",
        tiktok: "tiktok",
        youtube: "youtube",
        twitter: "twitter",
        weibo: "weibo",
      }

      const platform = platformMap[formState.platform]
      const useSms = loginMode === "sms" && supportsSmsLogin
      const qrRes = useSms
        ? await fetch(`${backendBaseUrl}/api/v1/auth/sms/start`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ platform, account_id: loginId, phone: loginPhone, login_role: loginRole }),
          })
        : await fetch(`${backendBaseUrl}/api/v1/auth/qrcode/generate?platform=${platform}&account_id=${encodeURIComponent(loginId)}&login_role=${loginRole}${refreshSessionId ? `&session_id=${encodeURIComponent(refreshSessionId)}` : ""}`, { method: "POST" })

      let qrData: any = null
      let rawText = ""
      try {
        rawText = await qrRes.text()
        qrData = rawText ? JSON.parse(rawText) : null
      } catch (err) {
        console.error("Failed to parse QR response", err, rawText)
      }

      if (!qrRes.ok || !qrData?.success) {
        throw new Error(describeApiError(
          qrData?.detail || qrData?.error || qrData?.message || rawText || `Status ${qrRes.status}`
        ))
      }

      // Step 2: 显示二维码
      setQrImage(qrData.qr_image)
      setBindingStatus("code")

      resumeLoginPolling(qrData.qr_id, qrData.verification ?? null)

    } catch (error) {
      console.error('API login error:', error)
      setBindingStatus("error")
      toast({
        variant: "destructive",
        title: "登录失败",
        description: error instanceof Error ? error.message : "请重试或联系管理员",
      })
    }
  }

  const handleSaveAccount = async () => {
    if (formState.id) {
      // 只提交这次真正在改的那一项，避免把「备注」写到「账号名」（或反过来）
      const updates: Record<string, string> = {}
      const editedValue = (formState.editTarget === "name" ? formState.name : formState.note).trim()
      if (formState.editTarget === "name") {
        if (!editedValue) {
          toast({ variant: "destructive", title: "账号名不能为空", description: "如只想清掉自定义名，请点击「还原账号名」" })
          return
        }
        updates.name = editedValue
      } else {
        updates.note = editedValue
      }
      // 微博数据回收依赖 uid，编辑时允许补填/修改（仅微博展示该输入框）
      const uid = (formState.userId || "").trim()
      if (formState.platform === "weibo" && uid) updates.user_id = uid
      try {
        const response = await fetch(`${backendBaseUrl}/api/v1/accounts/${formState.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(updates),
        })
        if (!response.ok) throw new Error("update failed")
        const targetLabel = formState.editTarget === "name" ? "账号名" : "备注"
        toast({ variant: "success", title: `${targetLabel}已更新`, description: editedValue || "已清空" })
        setDialogOpen(false)
        await queryClient.invalidateQueries({ queryKey: ["accounts"] })
        await refetch()
      } catch (error) {
        console.error(error)
        toast({ variant: "destructive", title: "更新失败", description: "请稍后再试" })
      }
      return
    }

    if (bindingStatus !== "success") {
      toast({
        title: "等待登录完成",
        description: usesQrFlow
          ? "请先点击“获取二维码”并在手机端确认登录"
          : "请先点击“浏览器登录”并在本机浏览器中完成登录",
      })
      return
    }

    const nickname = formState.name || "新账号"
    setDialogOpen(false)
    await refetch()
    toast({ variant: "success", title: "账号绑定成功", description: `${nickname} 已加入矩阵` })
  }

  // 还原账号名：从该账号自己的登录信息里重新解析平台显示名，不再使用自定义名
  const handleRestoreAccountName = async () => {
    if (!formState.id || restoringName) return
    setRestoringName(true)
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(formState.id)}/restore-name`, {
        method: "POST",
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || payload?.message || `还原失败（HTTP ${response.status}）`)
      }
      const restored = String(payload?.data?.name || "")
      setFormState((prev) => ({ ...prev, name: restored, editTarget: "name" }))
      toast({ variant: "success", title: "已还原为平台原始账号名", description: restored || formState.name })
      await queryClient.invalidateQueries({ queryKey: ["accounts"] })
      await refetch()
    } catch (error) {
      console.error("Restore account name error:", error)
      toast({
        variant: "destructive",
        title: "还原失败",
        description: error instanceof Error ? error.message : "请稍后再试，或手动填写账号名",
      })
    } finally {
      setRestoringName(false)
    }
  }

  const handleDelete = async (id: string) => {
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(id)}`, {
        method: "DELETE"
      })
      if (!response.ok) throw new Error("delete failed")
      toast({ title: "账号已删除", description: "该账号将不再参与自动化任务" })
      await refetch()
    } catch (error) {
      console.error(error)
      toast({ variant: "destructive", title: "删除失败", description: "请稍后再试" })
    }
  }

  const handleEnrichTikhub = async (account: Account) => {
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(account.id)}/enrich-tikhub`, {
        method: "POST"
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok || !data?.success) {
        throw new Error(data?.detail || data?.data?.reason || `反查失败（HTTP ${response.status}）`)
      }
      const info = data.data || {}
      if (info.updated) {
        toast({
          title: "账号信息已补全",
          description: `${info.name || info.original_name || account.name}（头像${info.avatar ? "已更新" : "未获取"}）`,
        })
      } else {
        toast({
          title: "反查完成",
          description: info.reason || "未发现可更新的信息（TikHub 可能未返回账号资料）",
        })
      }
      await queryClient.invalidateQueries({ queryKey: ["accounts"] })
      await refetch()
    } catch (error) {
      console.error("Enrich TikTok account error:", error)
      toast({
        variant: "destructive",
        title: "反查补全失败",
        description: error instanceof Error ? error.message : "请稍后再试",
      })
    }
  }

  const handleOpenCreatorCenter = async (account: Account) => {
    const accountId = account.id
    if (account.platform === "twitter") {
      toast({ title: "推特无网页创作中心", description: "推特账号通过 xurl 官方 API 发布，无需浏览器创作中心。" })
      return
    }
    try {
      const openResponse = await fetch(
        `${backendBaseUrl}/api/v1/accounts/${encodeURIComponent(accountId)}/creator-center/open`,
        { method: "POST" }
      )
      const openResult = await openResponse.json().catch(() => ({}))

      if (!openResponse.ok || !openResult?.success) {
        const reason = [openResult?.detail, openResult?.message, openResult?.error].find(value => typeof value === "string" && value.trim())
        throw new Error(reason || (openResponse.ok ? "浏览器服务未确认会话创建" : "浏览器启动失败（HTTP " + openResponse.status + "）"))
      }

      const sessionId = openResult?.data?.session_id
      if (typeof sessionId !== "string" || !sessionId) throw new Error("浏览器未返回可连接的会话")
      sessionStorage.setItem("prism-active-browser", JSON.stringify({ id: sessionId, platform: account.platform, kind: "creator", name: account.name, accountId: account.id }))
      window.dispatchEvent(new Event("prism-browser-open"))
      toast({ title: "创作者中心会话已创建", description: "正在等待远程浏览器首帧" })
    } catch (e) {
      console.error("Open Creator Center Error:", e)
      toast({ variant: "destructive", title: "打开失败", description: e instanceof Error ? e.message : String(e) })
    }
  }

  // 检查单个账号登录状态
  const checkAccountLoginStatus = async (accountId: string) => {
    try {
      const response = await fetch(`/api/v1/creator/check-login-status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_ids: [accountId] })
      })

      const result = await response.json().catch(() => ({}))
      if (!response.ok || !result.success) {
        throw new Error(result.detail || result.error || result.message || `请求失败 (${response.status})`)
      }

      applyLoginStatusDetails(result.details)
      notifyLoginCheckResult(result.details)
      await queryClient.invalidateQueries({ queryKey: ["accounts"] })
      await refetch()
    } catch (e) {
      console.error("Check Login Status Error:", e)
      toast({ variant: "destructive", title: "检测请求失败", description: describeCheckError(e) })
    }
  }


  const columns: ColumnDef<Account>[] = [
    {
      accessorKey: "account",
      header: "账号",
      cell: ({ row }) => {
        const originalName = (row.original as any).original_name || row.original.name
        const displayName = originalName || row.original.name
        // 自定义名（name）与平台原始名（original_name）不同时，用一行小字标出原始名
        const customName = row.original.name
        const isWechatMp = String(row.original.platform) === "wechat_mp"

        return (
          <div className="flex items-center gap-3">
            {isWechatMp && !row.original.avatar ? <span aria-hidden="true" className="grid h-10 w-10 shrink-0 place-items-center rounded-full border border-border/70 bg-card text-xs">微</span> : <img
              src={row.original.avatar || `https://api.dicebear.com/9.x/identicon/svg?seed=${encodeURIComponent(row.original.name)}`}
              alt={row.original.name}
              referrerPolicy="no-referrer"
              className="h-10 w-10 shrink-0 rounded-full border border-border/70 bg-card object-cover p-0.5"
            />}
            <div className="flex flex-col">
              <TooltipProvider delayDuration={150}>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      className="flex items-center gap-1 text-left font-medium text-sm hover:underline underline-offset-4"
                      onClick={() => handleOpenCreatorCenter(row.original)}
                    >
                      <span>{displayName}</span>
                      <ExternalLink className="h-3.5 w-3.5 text-muted-foreground" />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent side="top" className="border-border/70 bg-card text-foreground">
                    跳转创作中心
                  </TooltipContent>
                </Tooltip>
              </TooltipProvider>
              {customName !== displayName && customName && (
                <span className="text-[11px] text-muted-foreground" title={`原平台名：${displayName}`}>
                  原名 {displayName}
                </span>
              )}
            </div>
          </div>
        )
      },
    },
    {
      id: "platform_id",
      header: "平台 ID",
      cell: ({ row }) => {
        const userId = (row.original as any).user_id
        const accountId = row.original.id
        const displayAccountId = userId
        // const displayUid = accountId || userId

        const copyToClipboard = (text: string, label: string) => {
          navigator.clipboard.writeText(text).then(() => {
            toast({
              title: "已复制",
              description: `${label} 已复制到剪贴板`,
            })
          }).catch(() => {
            toast({
              variant: "destructive",
              title: "复制失败",
              description: "请手动复制",
            })
          })
        }

        return (
          <div className="flex flex-col items-start gap-1.5">
            <div
              className="flex items-center gap-1.5 cursor-pointer hover:bg-accent/40 px-1.5 py-0.5 rounded transition-colors group"
              onClick={() => copyToClipboard(displayAccountId, "账号ID")}
              title="点击复制"
            >
              <span className="text-[10px] text-foreground/40">账号ID:</span>
              <Badge variant="outline" className="text-[10px] px-1 py-0 h-4 border-border/80 text-muted-foreground font-mono group-hover:border-primary/50 group-hover:text-primary/70 transition-colors">
                {displayAccountId}
              </Badge>
            </div>
            {/* {displayUid && (
              <div
                className="flex items-center gap-1.5 cursor-pointer hover:bg-accent/40 px-1.5 py-0.5 rounded transition-colors group"
                onClick={() => copyToClipboard(displayUid, "UID")}
                title="点击复制"
              >
                <span className="text-[10px] text-foreground/40">UID:</span>
                <span className="text-xs text-foreground/70 font-mono group-hover:text-primary/70 transition-colors">{displayUid}</span>
              </div>
            )} */}
          </div>
        )
      }
    },
    {
      accessorKey: "platform",
      header: "平台",
      cell: ({ row }) => (
        <div className="flex justify-start">
          <Badge className="border-none bg-black text-xs hover:bg-accent/60">
            {String(row.original.platform) === "wechat_mp"
              ? (String((row.original as any).note || "").includes("服务号")
                  ? "微信服务号"
                  : String((row.original as any).note || "").includes("订阅号")
                    ? "微信订阅号"
                    : "微信公众号")
              : (platformLabelMap[row.original.platform] ?? row.original.platform)}
          </Badge>
        </div>
      ),
    },
    {
      id: "login_status",
      header: "登录状态",
      cell: ({ row }) => {
        // B站特殊处理：无论 login_status 是什么，都默认显示为在线（因为使用biliup库）
        const platform = row.original.platform
        let loginStatus = (row.original as any).login_status || "unknown"

        if (platform === "bilibili") {
          // B站账号始终显示为在线
          loginStatus = "logged_in"
        }

        const loginConfig = loginStatusMap[loginStatus] || { label: loginStatus, variant: "outline" }
        const accountId = row.original.id

        // 所有状态都可点击重新检测
        return (
          <div className="flex justify-start">
            <button
              onClick={() => checkAccountLoginStatus(accountId)}
              className="group transition-all"
            >
              <Badge
                variant={loginConfig.variant as any}
                className="border-none text-xs cursor-pointer group-hover:ring-2 group-hover:ring-border/50 group-hover:scale-105 transition-all"
              >
                {loginConfig.label}
              </Badge>
            </button>
          </div>
        )
      },
    },
    {
      accessorKey: "boundAt",
      header: "绑定时间",
      cell: ({ row }) => {
        const dateStr = row.original.boundAt
        if (!dateStr) return <span className="text-sm text-foreground/40">-</span>
        try {
          const date = new Date(dateStr)
          const formatted = `${(date.getMonth() + 1).toString().padStart(2, '0')}/${date.getDate().toString().padStart(2, '0')} ${date.getHours().toString().padStart(2, '0')}:${date.getMinutes().toString().padStart(2, '0')}`
          return <span className="text-sm text-foreground/70 font-mono">{formatted}</span>
        } catch (e) {
          return <span className="text-sm text-foreground/70">{dateStr}</span>
        }
      },
    },
    {
      accessorKey: "note",
      header: "备注",
      cell: ({ row }) => {
        const note = (row.original as any).note
        if (!note || note.startsWith("account_")) return <span className="text-foreground/30">-</span>
        return <span className="text-sm text-foreground/70">{note}</span>
      }
    },
    {
      id: "actions",
      header: () => <div className="text-right">操作</div>,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex justify-end gap-2">
          {(row.original.platform === "tiktok" || row.original.platform === "youtube" || row.original.platform === "weibo") && (
            <Button
              size="sm"
              variant="outline"
              className="h-8 rounded-xl px-3 text-xs border-border/70 bg-black hover:bg-accent/50"
              onClick={() => handleEnrichTikhub(row.original)}
              title="用 TikHub 反查补全账号名/头像"
            >
              <RefreshCcw className="h-3.5 w-3.5 mr-1" />
              补全
            </Button>
          )}
          <Button size="sm" variant="secondary" className="h-8 rounded-xl px-3 text-xs" onClick={() => openEditDialog(row.original)}>
            编辑
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="h-8 rounded-xl px-3 text-xs border-border/70 bg-black hover:bg-accent/50"
            onClick={() => setEnvSheet({ open: true, account: row.original })}
          >
            <MonitorSmartphone className="h-3.5 w-3.5 mr-1" />
            环境
          </Button>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button size="sm" variant="destructive" className="h-8 rounded-xl px-3 text-xs">
                删除
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>确认删除账号？</AlertDialogTitle>
                <AlertDialogDescription>该账号将从矩阵中移除，无法参与后续自动化任务。</AlertDialogDescription>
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
    <div className="mx-auto max-w-[1440px] space-y-5 px-4 py-4 md:px-6 md:py-5">
      <PageHeader
        eyebrow="PRISM / ACCOUNT MATRIX"
        title="账号管理"
        // description="集中管理矩阵账号，支持扫码绑定"
        actions={
          <>
            {showCookieImport && (
              <Dialog open={cookieImportOpen} onOpenChange={setCookieImportOpen}>
                <DialogTrigger asChild>
                  <Button variant="outline" className="rounded-2xl">
                    <KeyRound className="h-4 w-4" />
                    导入 Cookie
                  </Button>
                </DialogTrigger>
                <DialogContent className="max-w-xl">
                  <DialogHeader>
                    <DialogTitle>导入 Cookie 添加账号</DialogTitle>
                    <DialogDescription>
                      将浏览器中的 Cookie 导入到当前工作空间，系统会自动识别平台账号昵称。
                    </DialogDescription>
                  </DialogHeader>
                  <div className="space-y-4">
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div className="space-y-2">
                        <Label>平台</Label>
                        <Select value={cookieImportPlatform} onValueChange={setCookieImportPlatform}>
                          <SelectTrigger>
                            <SelectValue placeholder="选择平台" />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="douyin">抖音</SelectItem>
                            <SelectItem value="xiaohongshu">小红书</SelectItem>
                            <SelectItem value="bilibili">B站</SelectItem>
                            <SelectItem value="channels">视频号</SelectItem>
                            <SelectItem value="kuaishou">快手</SelectItem>
                            <SelectItem value="weibo">微博</SelectItem>
                          </SelectContent>
                        </Select>
                      </div>
                      <div className="space-y-2">
                        <Label>自定义昵称（选填）</Label>
                        <Input
                          value={cookieImportName}
                          onChange={(e) => setCookieImportName(e.target.value)}
                          placeholder="留空自动读取平台昵称"
                        />
                      </div>
                    </div>
                    <div className="space-y-2">
                      <Label>备注（选填）</Label>
                      <Input
                        value={cookieImportRemark}
                        onChange={(e) => setCookieImportRemark(e.target.value)}
                        placeholder="如：主号 / 品牌官号"
                      />
                    </div>
                    <div className="space-y-2">
                      <Label>Cookie 内容</Label>
                      <Textarea
                        rows={6}
                        value={cookieImportText}
                        onChange={(e) => setCookieImportText(e.target.value)}
                        placeholder="粘贴 Chrome F12 → Network 请求头中的 Cookie 字符串，或 Cookie-Editor 导出的 JSON"
                        className="font-mono text-xs"
                      />
                    </div>
                  </div>
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setCookieImportOpen(false)} disabled={cookieImporting}>
                      取消
                    </Button>
                    <Button onClick={() => void handleCookieImport()} disabled={cookieImporting || !cookieImportText.trim()}>
                      {cookieImporting ? (
                        <>
                          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                          导入中...
                        </>
                      ) : (
                        "确认导入"
                      )}
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
            )}
            <Dialog
              open={dialogOpen}
              onOpenChange={(open) => {
                setDialogOpen(open)
                if (!open) setAddingWechatMp(false)
                if (open && !formState.id && !activeSessionRef.current) {
                  // 新绑定：给本次弹窗会话生成稳定 account_id（短信/Cookie 导入复用）
                  setBindAccountId(`account_${Date.now()}`)
                }
                // Closing the layout keeps the active login browser and polling alive.
                // Only the explicit Cancel action cancels the login session.
              }}
            >
              <DialogTrigger asChild>
                <Button className="rounded-2xl">
                  <Plus className="h-4 w-4" />
                  添加账号
                </Button>
              </DialogTrigger>
              <DialogContent className="max-h-[90vh] overflow-y-auto">
                <DialogHeader>
                  <DialogTitle>{formState.id ? "编辑账号" : "新添账号"}</DialogTitle>
                  <DialogDescription>选择平台、昵称并添加账号</DialogDescription>
                </DialogHeader>
                <div className="space-y-4">
                  <div className="space-y-2">
                    <Label>平台</Label>
                    <Select
                      value={addingWechatMp && !formState.id ? "wechat_mp" : formState.platform}
                      onValueChange={(value: PlatformKey | "wechat_mp") => {
                        void cancelBinding()
                        setBindingStatus("idle")
                        setQrImage(null)
                        setLoginMode("qrcode")
                        setWeiboLoginMode("qrcode")
                        setLoginRole("creator")
                        setLoginPhone("")
                        setAddingWechatMp(value === "wechat_mp")
                        if (value === "wechat_mp") return
                        setFormState((prev) => ({ ...prev, platform: value }))
                      }}
                      disabled={!!formState.id}
                    >
                      <SelectTrigger>
                        <SelectValue placeholder="选择平台" />
                      </SelectTrigger>
                      <SelectContent>
                        {!formState.id && <SelectItem value="wechat_mp">微信公众号 / 服务号</SelectItem>}
                        {visiblePlatformOptions.map((key) => (
                          <SelectItem key={key} value={key}>
                            {platformLabelMap[key] || key}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  {addingWechatMp && !formState.id ? (
                    <WechatMpLogin verifySaved={async (accountId) => {
              const latest = await refetch()
              return Boolean(latest.isSuccess && latest.data?.data.some(
                (item: Account) => item.id === accountId && String(item.platform) === "wechat_mp"
              ))
            }} />
                  ) : <>
                  {formState.id ? (
                    <div className="space-y-3 rounded-2xl border border-border/70 bg-card p-4">
                      <div className="space-y-1">
                        <Label>这次要改</Label>
                        <div className="grid grid-cols-2 gap-2">
                          {([
                            { value: "name", label: "账号名", hint: "列表「账号」列显示的名字" },
                            { value: "note", label: "备注", hint: "只给自己看的说明" },
                          ] as const).map((option) => {
                            const active = formState.editTarget === option.value
                            return (
                              <button
                                key={option.value}
                                type="button"
                                aria-pressed={active}
                                onClick={() => setFormState((prev) => ({ ...prev, editTarget: option.value }))}
                                className={`rounded-xl border px-3 py-2 text-left transition-colors ${
                                  active
                                    ? "border-primary/70 bg-accent text-foreground"
                                    : "border-border/70 bg-background text-foreground/70 hover:bg-accent/40"
                                }`}
                              >
                                <span className="block text-sm font-medium">{option.label}</span>
                                <span className="block text-[11px] text-muted-foreground">{option.hint}</span>
                              </button>
                            )
                          })}
                        </div>
                      </div>
                      {formState.editTarget === "name" ? (
                        <div className="space-y-2">
                          <Label htmlFor="account-name">账号名</Label>
                          <Input
                            id="account-name"
                            maxLength={100}
                            placeholder="填写这个账号在列表里显示的名字"
                            value={formState.name}
                            onChange={(event) => setFormState((prev) => ({ ...prev, name: event.target.value }))}
                          />
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              className="h-8 rounded-xl px-3 text-xs border-border/70 bg-black hover:bg-accent/50"
                              disabled={restoringName}
                              onClick={() => void handleRestoreAccountName()}
                            >
                              {restoringName ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="mr-1 h-3.5 w-3.5" />}
                              还原账号名
                            </Button>
                            <span className="text-[11px] text-muted-foreground">还原会把名字改回平台上的原始显示名，备注不受影响</span>
                          </div>
                        </div>
                      ) : (
                        <div className="space-y-2">
                          <Label htmlFor="account-note">备注</Label>
                          <Input
                            id="account-note"
                            maxLength={500}
                            placeholder="给这个账号加个说明，留空即清空备注"
                            value={formState.note}
                            onChange={(event) => setFormState((prev) => ({ ...prev, note: event.target.value }))}
                          />
                          <p className="text-[11px] text-muted-foreground">改备注不会改动账号名</p>
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <Label>备注（可选）</Label>
                      <Input
                        placeholder="为账号添加备注"
                        value={formState.name}
                        onChange={(event) => setFormState((prev) => ({ ...prev, name: event.target.value }))}
                      />
                    </div>
                  )}
                  {formState.id && formState.platform === "weibo" && (
                    <div className="space-y-2 rounded-2xl border border-border/70 bg-card p-4">
                      <Label htmlFor="weibo-uid">微博 uid（数据回收需要）</Label>
                      <Input
                        id="weibo-uid"
                        inputMode="numeric"
                        placeholder="例如 1234567890，或 https://weibo.com/u/1234567890"
                        value={formState.userId || ""}
                        onChange={(event) => setFormState((prev) => ({ ...prev, userId: event.target.value }))}
                      />
                      <p className="text-[11px] text-muted-foreground">
                        浏览器登录成功后会自动写入 uid；若未取到，请手动填写微博 uid 后再保存。数据回收只使用 uid，不使用 cookie。
                      </p>
                    </div>
                  )}
                  {!formState.id && formState.platform === "youtube" && (
                    <div className="space-y-2 rounded-2xl border border-border/70 bg-card p-4">
                      <Label>YouTube 频道（可选，自动解析）</Label>
                      <div className="flex items-center gap-2">
                        <Input
                          placeholder="频道名 / @handle / 频道链接"
                          value={youtubeChannelInput}
                          onChange={(event) => {
                            setYoutubeChannelInput(event.target.value)
                            setYoutubeResolved(null)
                          }}
                        />
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          className="shrink-0 rounded-xl"
                          disabled={youtubeResolving || !youtubeChannelInput.trim()}
                          onClick={handleResolveYoutubeChannel}
                        >
                          {youtubeResolving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                          解析
                        </Button>
                      </div>
                      {youtubeResolved && (
                        <div className="flex items-center gap-2 rounded-xl border border-border/60 bg-background p-2 text-xs text-foreground/80">
                          <img
                            src={youtubeResolved.avatar || `https://api.dicebear.com/9.x/identicon/svg?seed=${encodeURIComponent(youtubeResolved.name || "yt")}`}
                            alt=""
                            referrerPolicy="no-referrer"
                            className="h-7 w-7 rounded-full border border-border/60 object-cover"
                          />
                          <div className="min-w-0 flex-1">
                            <p className="truncate font-medium">{youtubeResolved.name || youtubeResolved.channel_id}</p>
                            <p className="truncate font-mono text-[10px] text-muted-foreground">{youtubeResolved.channel_id}</p>
                          </div>
                          <Badge variant="outline" className="text-[10px]">已解析</Badge>
                        </div>
                      )}
                      <p className="text-[11px] text-muted-foreground">
                        解析后会自动预填频道名和 ID；登录完成后真实信息将自动回填
                      </p>
                    </div>
                  )}
                  {!formState.id && formState.platform === "twitter" && (
                    <TwitterBindPanel
                      onLoginDone={() => {
                        setBindingStatus("success")
                        queryClient.invalidateQueries({ queryKey: ["accounts"] })
                        void refetch()
                      }}
                    />
                  )}
                  {!formState.id && formState.platform !== "twitter" && (
                    <div className="rounded-2xl border border-border/70 bg-card p-4 [&_button]:border [&_button]:border-zinc-600">
                      <p className="text-sm font-semibold">登录账号</p>
                      {formState.platform === "douyin" && <div className="mt-4 space-y-2">
                        <Label htmlFor="douyin-login-role">账号身份</Label>
                        <Select value={loginRole} disabled={bindingStatus !== "idle"} onValueChange={(value) => {
                          setLoginRole(value as "creator" | "mcn")
                          setLoginMode("qrcode")
                        }}>
                          <SelectTrigger id="douyin-login-role" className="w-full"><SelectValue /></SelectTrigger>
                          <SelectContent>
                            <SelectItem value="creator">创作者</SelectItem>
                            <SelectItem value="mcn">MCN 机构</SelectItem>
                          </SelectContent>
                        </Select>
                        <p className="text-xs text-muted-foreground">{loginRole === "mcn" ? "使用机构账号登录 MCN 中心。" : "使用个人抖音账号登录创作者中心。"}</p>
                      </div>}
                      <div className="mt-4 space-y-2">
                        <p className="text-xs font-medium">登录方式</p>
                        <div className="flex gap-1 rounded-md border border-zinc-600 bg-muted/30 p-1" role="group" aria-label="登录方式">
                          {formState.platform === "weibo" && (<>
                            <Button type="button" size="sm" className={`flex-1 ${weiboLoginMode === "qrcode" ? "bg-foreground text-background hover:bg-foreground/90" : "bg-transparent text-muted-foreground hover:bg-muted"}`} variant="outline" aria-pressed={weiboLoginMode === "qrcode"} disabled={["pending", "logging_in", "success"].includes(bindingStatus)} onClick={() => { if (bindingStatus === "idle") { setWeiboLoginMode("qrcode"); return; } if (bindingStatus === "code") { void cancelBinding(); setBindingStatus("idle"); setWeiboLoginMode("qrcode") } }}>扫码登录</Button>
                            <Button type="button" size="sm" className={`flex-1 ${weiboLoginMode === "browser" ? "bg-foreground text-background hover:bg-foreground/90" : "bg-transparent text-muted-foreground hover:bg-muted"}`} variant="outline" aria-pressed={weiboLoginMode === "browser"} disabled={["pending", "logging_in", "success"].includes(bindingStatus)} onClick={() => { if (bindingStatus === "idle") { setWeiboLoginMode("browser"); return; } if (bindingStatus === "code") { void cancelBinding(); setBindingStatus("idle"); setWeiboLoginMode("browser") } }}>浏览器登录</Button>
                          </>)}
                          {formState.platform !== "weibo" && <Button type="button" size="sm" className={`flex-1 ${loginMode === "qrcode" ? "bg-foreground text-background hover:bg-foreground/90" : "bg-transparent text-muted-foreground hover:bg-muted"}`} variant="outline" aria-pressed={loginMode === "qrcode"} disabled={bindingStatus !== "idle"} onClick={() => setLoginMode("qrcode")}>{isQrPlatform ? "扫码登录" : "浏览器登录"}</Button>}
                          {supportsSmsLogin && <Button type="button" size="sm" className={`flex-1 ${loginMode === "sms" ? "bg-foreground text-background hover:bg-foreground/90" : "bg-transparent text-muted-foreground hover:bg-muted"}`} variant="outline" aria-pressed={loginMode === "sms"} disabled={bindingStatus !== "idle"} onClick={() => setLoginMode("sms")}>短信验证码</Button>}
                        </div>
                      </div>
                      {!supportsSmsLogin && <p className="mt-2 text-xs text-muted-foreground">此平台未提供独立的手机号短信登录入口，请使用现有登录方式。</p>}
                      {loginMode === "sms" && supportsSmsLogin && <div className="mt-3 space-y-2">
                        <Label htmlFor="login-phone">手机号</Label>
                        <Input id="login-phone" inputMode="tel" autoComplete="tel" placeholder="请输入中国大陆手机号" value={loginPhone} disabled={!["idle", "error"].includes(bindingStatus)} onChange={event => setLoginPhone(event.target.value.replace(/[^0-9]/g, "").slice(0, 11))} />
                      </div>}
                      <p className="mt-3 text-xs text-muted-foreground">
                        {smsVerification ? smsVerification.stage === "platform_verification" ? "请使用原设备扫描下方二维码完成身份验证。" : smsVerification.stage === "code" ? "请提供手机收到的验证码" : "请先获取短信验证码；遇到安全验证时打开远程验证画面。" : loginMode === "sms" && supportsSmsLogin ? "输入手机号后开始验证码登录" : isQrPlatform
                          ? "点击按钮获取二维码"
                          : formState.platform === "weibo"
                            ? weiboLoginMode === "qrcode"
                              ? "点击按钮获取微博二维码，用微博 App 扫码并在手机上确认即可绑定"
                              : "微博浏览器登录会打开本机浏览器窗口等待手动完成（最长 10 分钟）；也可从本机 Chrome 导入已登录会话"
                            : "TikTok / YouTube 需用浏览器登录（不支持扫码）"}
                      </p>
                      <div className="mt-4 flex flex-col items-center justify-center gap-3 py-4">
                        {bindingStatus === "idle" && (
                          <div className="flex flex-col items-center gap-2">
                            <Button variant="secondary" disabled={isSmsLogin && !isSmsPhoneValid} onClick={startBinding}>
                              {usesQrFlow ? (
                                <QrCode className="h-4 w-4" />
                              ) : (
                                <MonitorSmartphone className="h-4 w-4" />
                              )}
                              {loginMode === "sms" && supportsSmsLogin ? "开始验证码登录" : usesQrFlow ? "获取二维码" : "浏览器登录"}
                            </Button>
                            {formState.platform === "weibo" && (
                              <Button
                                type="button"
                                variant="outline"
                                className="rounded-xl"
                                onClick={() => void startBrowserLogin("import-chrome")}
                              >
                                <MonitorSmartphone className="h-4 w-4" />
                                从本机 Chrome 导入
                              </Button>
                            )}
                            {formState.platform === "weibo" && isWeiboQrLogin && (
                              <p className="max-w-xs text-center text-[11px] leading-4 text-muted-foreground">
                                扫码登录会直接写入 Cookie 并自动回填微博 uid；也可切到「浏览器登录」打开本机浏览器，或从本机 Chrome 导入已登录会话。
                              </p>
                            )}
                            {formState.platform === "weibo" && !isWeiboQrLogin && (
                              <p className="max-w-xs text-center text-[11px] leading-4 text-muted-foreground">
                                浏览器登录会打开本机浏览器窗口等待手动完成（最长 10 分钟），成功后自动入库并回填 uid；若 uid 缺失，可在账号「编辑」中补填。
                              </p>
                            )}
                          </div>
                        )}
                        {bindingStatus === "pending" && (
                          <div className="flex flex-col items-center gap-2 text-sm text-foreground/70 w-full px-8">
                            <Loader2 className="h-6 w-6 animate-spin text-foreground" />
                            <span>{loginMode === "sms" && supportsSmsLogin ? "正在准备验证码登录…" : usesQrFlow ? "正在初始化二维码..." : "正在启动浏览器 / 检测登录态..."}</span>
                            <Progress value={33} className="w-full h-1 mt-2" />
                          </div>
                        )}
                        {bindingStatus === "code" && isWeiboQrLogin && !activeSessionRef.current && (
                          <WeiboQrcodeLogin
                            key={bindAccountId}
                            accountId={bindAccountId}
                            // 用户填了昵称/备注才传给后端；留空时由后端按微博资料回填，避免把占位昵称写进账号名
                            name={formState.name.trim() || undefined}
                            note={formState.note.trim() || undefined}
                            onBound={() => {
                              stopPolling()
                              setBindingStatus("success")
                              toast({ variant: "success", title: "登录成功", description: "微博账号已绑定并同步。" })
                              void queryClient.invalidateQueries({ queryKey: ["accounts"] })
                              void refetch()
                              setTimeout(() => {
                                setDialogOpen(false)
                                setBindingStatus("idle")
                              }, 500)
                            }}
                          />
                        )}
                        {activeSessionRef.current && <Button type="button" variant="outline" onClick={() => void cancelBinding()}>结束登录会话</Button>}
                        {activeSessionRef.current && ["code", "logging_in"].includes(bindingStatus) && <Button size="sm" variant="ghost" onClick={() => resumeLoginPolling(activeSessionRef.current!, smsVerification)}>刷新登录状态</Button>}
                        {bindingStatus === "logging_in" && (
                          <div role="status" aria-live="polite" className="flex flex-col items-center gap-3 py-8 text-sm text-foreground/70">
                            {activeSessionRef.current ? <>
                              <Loader2 className="h-8 w-8 animate-spin text-foreground" />
                              <span className="font-medium text-foreground">{formState.platform === "channels" ? "请选择要登录的视频号" : loginMode === "qrcode" ? "已扫码，正在确认登录…" : "登录中…"}</span>
                              <span>{formState.platform === "channels" ? "请在本弹窗下方完成账号选择，完成后自动同步到账号列表" : loginMode === "qrcode" ? "请在手机上确认登录，确认后会自动同步账号" : "正在确认验证结果并同步账号，请稍候"}</span>
                            </> : <>
                              <p>登录连接已中断，请重新开始登录。</p>
                              <Button variant="secondary" onClick={startBinding}>重新开始登录</Button>
                            </>}
                            {activeSessionRef.current && (loginMode === "sms" || formState.platform === "channels") && <div className="w-full space-y-3 text-left">
                              {formState.platform !== "channels" && <p className="text-xs text-muted-foreground">如果平台要求选择关联账号或继续验证，请直接在下方画面操作。选择完成后会自动同步账号。</p>}
                              <RemoteLoginView sessionId={activeSessionRef.current} />
                            </div>}
                          </div>
                        )}
                        {!isQrPlatform && activeSessionRef.current && ["code", "logging_in"].includes(bindingStatus) && <RemoteLoginView sessionId={activeSessionRef.current} openByDefault />}
                        {bindingStatus === "code" && (qrImage || smsVerification || riskNotice) && (
                          <div className="flex flex-col items-center gap-3">
                            {!smsVerification && qrImage && isQrPlatform && <>
                            <NextImage
                              src={qrImage}
                              alt="登录二维码"
                              width={200}
                              height={200}
                              className="h-40 w-40 rounded-2xl border border-border/70 bg-card p-3"
                            />
                            <p className="text-xs text-muted-foreground">请使用 {platformLabelMap[formState.platform]} App 扫码</p>
                            </>}
                            {loginRole === "mcn" && smsVerification?.stage === "choose" && activeSessionRef.current && <LoginIdentityQr sessionId={activeSessionRef.current} />}
                            {smsVerification && !platformVerificationOpen && !["account_selection", "platform_verification"].includes(smsVerification.stage) && (
                              <div className="w-full space-y-3 rounded-xl border border-border p-3 text-left">
                                <p className="text-sm font-semibold">{smsVerification.stage === "secondary" ? "二次手机号验证" : "短信身份验证"}</p>
                                {smsVerification.stage === "choose" ? (
                                  <>
                                    <p className="text-xs text-muted-foreground">点击发送验证码，收到后在这里输入。</p>
                                    <Button size="sm" disabled={smsBusy} onClick={() => void handleSmsAction("request")}>获取验证码</Button>
                                  </>
                                ) : (
                                  <>
                                    <p className="text-xs text-muted-foreground">接收手机号：{smsVerification.phone || "账号绑定的手机"}</p>
                                    {smsVerification.stage === "secondary" && <p role="status" className="text-xs text-muted-foreground">平台要求再次验证手机号。请在下方画面点击获取语音验证码，收到后在这里输入。</p>}
                                    <Label htmlFor="douyin-sms-code">{smsVerification.stage === "secondary" ? "二次验证码" : "短信验证码"}</Label>
                                    <Input id="douyin-sms-code" inputMode="numeric" autoComplete="one-time-code" maxLength={8} placeholder="请输入验证码" value={smsCode} disabled={smsBusy} onChange={event => setSmsCode(event.target.value.replace(/[^0-9]/g, ""))} />
                                    <div className="flex flex-wrap gap-2">
                                      <Button size="sm" disabled={smsBusy || !/^[0-9]{4,8}$/.test(smsCode)} onClick={() => void handleSmsAction("submit")}>{smsBusy ? "处理中…" : "验证"}</Button>
                                      {smsVerification.stage !== "secondary" && <Button size="sm" variant="secondary" disabled={smsBusy || smsVerification.resend_after > 0} onClick={() => void handleSmsAction("resend")}>{smsVerification.resend_after > 0 ? `${smsVerification.resend_after} 秒后重新发送` : "重新发送"}</Button>}
                                    </div>
                                  </>
                                )}
                                {smsVerification.error && <p role="alert" className="text-xs text-destructive">{smsVerification.error.replace("请在登录浏览器中手动完成安全验证。", "请在下方验证画面中完成验证。")}</p>}
                                {smsMessage && smsMessage !== smsVerification.error && <p role="status" className="text-xs text-muted-foreground">{smsMessage.replace("请在登录浏览器中手动完成安全验证。", "请在下方验证画面中完成验证。")}</p>}
                                <p className="text-xs text-muted-foreground">验证通过后会自动完成绑定。平台要求安全验证时，请打开下面的远程验证画面手动完成。</p>
                              </div>
                            )}
                            {smsVerification?.stage === "account_selection" && !platformVerificationOpen && <div className="w-full space-y-3 rounded-xl border border-border p-3 text-left">
                              <p className="text-sm font-semibold">选择要登录的{formState.platform === "channels" ? "视频号" : "抖音账号"}</p>
                              <p className="text-xs text-muted-foreground">请选择本次需要绑定的账号，完成后自动同步。</p>
                              {formState.platform !== "channels" && <Button size="sm" variant="secondary" onClick={() => setPlatformVerificationOpen(true)}>查看平台身份验证 / 原设备扫码</Button>}
                              {smsVerification.accounts?.map(account => <button key={account.account_id} type="button" disabled={smsBusy} onClick={() => void handleSmsAction("select_account", account.account_id)} className="flex w-full items-center gap-3 rounded-lg border border-border p-3 text-left hover:bg-accent disabled:opacity-50">
                                {account.avatar && <img src={account.avatar} alt="" className="h-10 w-10 rounded-full object-cover" />}
                                <span><span className="block text-sm font-medium">{account.name}</span>{formState.platform !== "channels" && <span className="block text-xs text-muted-foreground">抖音号：{account.account_id}</span>}</span>
                              </button>)}
                              {smsMessage && <p role="status" className="text-xs text-destructive">{smsMessage}</p>}
                              {formState.platform === "channels" && activeSessionRef.current && <RemoteLoginView sessionId={activeSessionRef.current} />}
                            </div>}
                            {platformVerificationOpen && activeSessionRef.current && <div className="w-full space-y-3 rounded-xl border border-border p-3 text-left">
                              <p className="text-sm font-semibold">平台身份验证 / 原设备扫码</p>
                              <LoginIdentityQr sessionId={activeSessionRef.current} />
                              <Button type="button" size="sm" variant="ghost" onClick={() => setPlatformVerificationOpen(false)}>返回登录状态</Button>
                            </div>}
                            {smsVerification?.stage === "platform_verification" && !platformVerificationOpen && <div role="status" className="space-y-2 text-center"><p className="text-xs">账号已选择，身份验证尚未完成。当前登录会话已保留。</p><Button type="button" size="sm" onClick={() => setPlatformVerificationOpen(true)}>继续原设备扫码验证</Button></div>}
                            {riskNotice && !platformVerificationOpen && !["account_selection", "platform_verification"].includes(smsVerification?.stage || "") && (
                              <div className="flex w-full flex-col gap-1 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-left">
                                <p className="flex items-center gap-1 text-xs font-medium text-amber-400">
                                  <MonitorSmartphone className="h-3.5 w-3.5 shrink-0" />
                                  需要手动验证
                                </p>
                                <p className="text-[11px] leading-4 text-amber-200/80">{riskNotice}</p>
                                <p className="text-[10px] leading-4 text-amber-200/50">
                                  请打开下方远程验证画面完成验证；通过后会继续登录并绑定。
                                </p>
                              </div>
                            )}
                            {activeSessionRef.current && (smsVerification || riskNotice) && !platformVerificationOpen && !["account_selection", "platform_verification"].includes(smsVerification?.stage || "") && <RemoteLoginView
                              key={activeSessionRef.current}
                              sessionId={activeSessionRef.current}
                              openByDefault={false}
                            />}
                            <Button size="sm" variant="ghost" className="rounded-xl bg-black" onClick={startBinding}>
                              {smsVerification ? "重新开始登录" : "刷新二维码"}
                            </Button>
                          </div>
                        )}
                        {bindingStatus === "browser" && (
                          <div className="flex flex-col items-center gap-2 text-sm text-foreground/70 w-full px-8">
                            <Loader2 className="h-6 w-6 animate-spin text-foreground" />
                            <span>正在检测登录态，请稍候...</span>
                            <p className="text-xs text-muted-foreground">可查看弹出的浏览器窗口确认状态，完成后会自动刷新账号列表</p>
                            <Progress value={50} className="w-full h-1 mt-2" />
                          </div>
                        )}
                        {bindingStatus === "success" && (
                          <div className="flex flex-col items-center gap-2 rounded-2xl border border-border bg-black p-3 text-sm text-white">
                            <span>登录成功，账号已验证</span>
                          </div>
                        )}
                        {bindingStatus === "error" && (
                          <div className="flex flex-col items-center gap-2 rounded-2xl border border-border bg-black p-3 text-sm text-white">
                            <span>{isSmsLogin ? "短信登录中断，请重新开始短信登录" : usesQrFlow ? "连接出错，请重新获取二维码" : "连接出错，请重新开始浏览器登录"}</span>
                            <Button size="sm" variant="ghost" className="rounded-xl bg-black" disabled={isSmsLogin && !isSmsPhoneValid} onClick={startBinding}>
                              {isSmsLogin ? "重新开始短信登录" : usesQrFlow ? "重新获取" : "重新开始"}
                            </Button>
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                  </>}
                </div>
                <DialogFooter>
                  <Button variant="ghost" className="rounded-2xl border border-border/70 bg-black" onClick={() => { cancelBinding(); setAddingWechatMp(false); setDialogOpen(false) }}>
                    取消
                  </Button>
                  {(!addingWechatMp || !!formState.id) && <Button className="rounded-2xl" disabled={bindingStatus === "logging_in"} onClick={handleSaveAccount}>
                    {formState.id ? "保存修改" : bindingStatus === "success" ? "完成绑定" : "下一步"}
                  </Button>}
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </>
        }
      />

      <PageSection
        title="账号列表"
        description={`当前已绑定 ${accounts.length} 个矩阵账号${isFetching ? " · 刷新中..." : ""}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="default"
              className="rounded-2xl"
              onClick={async () => {
                setIsStatusChecking(true)
                try {
                  // 高并发检测所有账号：收集所有账号ID，传给Worker一次性检查
                  const allAccountIds = accounts.map(acc => acc.id)
                  if (allAccountIds.length === 0) {
                    toast({ title: "无账号", description: "当前没有账号可检测" })
                    return
                  }

                  const res = await fetch(`/api/v1/creator/check-login-status`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ account_ids: allAccountIds })  // 传入所有账号ID
                  })
                  const json = await res.json().catch(() => ({}))
                  if (res.ok && json.success) {
                    applyLoginStatusDetails(json.details)
                    notifyLoginCheckResult(json.details)
                    await queryClient.invalidateQueries({ queryKey: ["accounts"] })
                    await refetch()
                    return
                  }
                  toast({ variant: "destructive", title: "检测请求失败", description: describeCheckError(json.detail || json.error || json.message || `请求失败 (${res.status})`) })
                } catch (e) {
                  toast({ variant: "destructive", title: "检测请求失败", description: describeCheckError(e) })
                } finally {
                  setIsStatusChecking(false)
                }
              }}
              disabled={isFetching || isStatusChecking}
            >
              {isStatusChecking ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCcw className="h-4 w-4" />}
              {isStatusChecking ? "检测中..." : "检测所有账号登录状态"}
            </Button>
            <Button
              variant="destructive"
              className="rounded-2xl"
              onClick={async () => {
                try {
                  const res = await fetch(`${backendBaseUrl}/api/v1/accounts/invalid`, { method: "DELETE" })
                  const json = await res.json()
                  if (json.success) {
                    toast({
                      title: "清理完成",
                      description: json.message || `已删除 ${json.count || 0} 个失效账号`
                    })
                    refetch()
                  } else {
                    throw new Error(json.message || '删除失败')
                  }
                } catch (e) {
                  toast({ variant: "destructive", title: "清理失败", description: String(e) })
                }
              }}
            >
              一键清理异常账号
            </Button>
          </div>
        }
      >
        <div className="flex flex-wrap gap-4">
          <Input
            ref={keywordInputRef}
            placeholder="输入名称或 ID 搜索..."
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            className="max-w-sm rounded-2xl border-border/70 bg-card text-foreground placeholder:text-foreground/40"
          />
          <div className="ml-auto">
            <Tabs value={activeTab} onValueChange={(value) => setActiveTab(value as PlatformKey)}>
              <TabsList className="flex flex-wrap gap-2 rounded-2xl bg-card p-1 border border-border/70 backdrop-blur-sm">
                {visiblePlatformTabs.map((tab) => (
                  <TabsTrigger
                    key={tab.value}
                    value={tab.value}
                    className="rounded-xl px-4 text-xs md:text-sm text-foreground/70 data-[state=active]:bg-foreground/90 data-[state=active]:text-background data-[state=active]:shadow-inner border border-transparent data-[state=active]:border-border/80 transition-colors"
                  >
                    {tab.label}
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
          </div>
        </div>

        {isLoading && (
          <div className="rounded-2xl border border-border/70 bg-card p-6 text-sm text-muted-foreground">
            正在加载账号列表...
          </div>
        )}
        <DataTable columns={columns} data={filteredAccounts} pageSize={8} />
      </PageSection>

      <AccountEnvironmentSheet
        accountId={envSheet.account?.id || ""}
        accountName={envSheet.account?.name || ""}
        platform={envSheet.account?.platform || ""}
        open={envSheet.open}
        onOpenChange={(open) => setEnvSheet((prev) => ({ ...prev, open }))}
      />
    </div>
  )
}
