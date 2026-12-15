"use client"

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import {
    Boxes,
    Download,
    Loader2,
    Trash2,
    RefreshCcw,
    Server,
    Sparkles,
    Puzzle,
    Component,
    Hammer,
    Power,
    ExternalLink,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { useToast } from "@/components/ui/use-toast"
import { PageHeader } from "@/components/layout/page-scaffold"
import { McpPanel, PluginPanel } from "@/components/hermes/hermes-config-panels"
import { cn } from "@/lib/utils"
import { API_ENDPOINTS } from "@/lib/env"
import { resolveRuntimeBackendBase } from "@/lib/runtime-backend"
import CatalogToolsSection from "./catalog-tools"

interface DevTool {
    id: string
    name: string
    type: string
    repo: string
    description: string
    install_path: string
    installed: boolean
    launchable?: boolean
    buildable?: boolean
    enabled?: boolean
    category?: string
    install_url?: string
    note?: string
}

const TYPE_META: Record<string, { label: string; icon: any; color: string }> = {
    skill: { label: "Skill", icon: Sparkles, color: "bg-black text-white border-border" },
    mcp: { label: "MCP", icon: Server, color: "bg-black text-white border-border" },
    plugin: { label: "插件", icon: Puzzle, color: "bg-black text-white border-border" },
    component: { label: "组件", icon: Component, color: "bg-black text-white border-border" },
}

const CATEGORY_TABS = [
    { key: "all", label: "全部" },
    { key: "skill", label: "Skill" },
    { key: "mcp", label: "MCP" },
    { key: "plugin", label: "插件" },
    { key: "component", label: "组件" },
    { key: "browser", label: "浏览器" },
    { key: "catalog", label: "业务工具" },
]

const BROWSER_COMPONENTS = [
    { id: "firefox", name: "Firefox", description: "Firefox 浏览器，使用 Playwright 驱动，与 Google Chrome 并存。", platform: "macOS / Windows / Linux" },
    { id: "patchright", name: "Patchright 自动化驱动", description: "项目 Chromium 自动化驱动；不启用 Chrome for Testing。", platform: "macOS / Windows / Linux" },
]

function DevToolsGrid({
    visibleTools,
    renderToolCard,
}: {
    visibleTools: DevTool[]
    renderToolCard: (tool: DevTool) => ReactNode
}) {
    return (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {visibleTools.length === 0 ? (
                <div className="col-span-full rounded-xl border border-border/70 bg-card/40 py-12 text-center text-muted-foreground">
                    该分类下暂无可用工具
                </div>
            ) : (
                visibleTools.map(renderToolCard)
            )}
        </div>
    )
}

export default function ToolsPage() {
    const queryClient = useQueryClient()
    const { toast } = useToast()
    const [base, setBase] = useState(API_ENDPOINTS.base)
    const [hermesRefreshKey, setHermesRefreshKey] = useState(0)
    const [browserRuntime, setBrowserRuntime] = useState<any>(null)
    const [browserAction, setBrowserAction] = useState<string | null>(null)
    const [providerAction, setProviderAction] = useState<Record<string, boolean>>({})

    const refreshBrowserRuntime = useCallback(async () => {
        try {
            // 桌面壳（Electron）优先走 IPC；网页模式走后端状态接口兜底（与 settings 钩子一致）。
            const api = (window as any).electronAPI?.browserRuntime
            if (api?.getStatus) {
                const result = await api.getStatus()
                if (result?.success) {
                    setBrowserRuntime(result.browserRuntimeInfo)
                    return
                }
            }
            const res = await fetch(`${base}/api/v1/system/browser-runtime/status`, { cache: "no-store" })
            const data = await res.json().catch(() => ({}))
            if (data?.success !== false && data?.browserRuntimeInfo) {
                setBrowserRuntime(data.browserRuntimeInfo)
            }
        } catch {
            // 忽略，保留现有状态
        }
    }, [base])

    useEffect(() => {
        let active = true
        resolveRuntimeBackendBase()
            .catch(() => API_ENDPOINTS.base)
            .then((url) => {
                if (active) setBase(url)
            })
        return () => {
            active = false
        }
    }, [])

    useEffect(() => { void refreshBrowserRuntime() }, [refreshBrowserRuntime])

    const changeBrowser = async (id: string, action: "install" | "uninstall") => {
        const api = (window as any).electronAPI?.browserRuntime
        setBrowserAction(`${action}:${id}`)
        try {
            let result: any
            // 桌面壳（Electron）优先走 IPC；网页模式走后端 HTTP 接口兜底（与 settings 钩子一致）。
            if (api?.[action]) {
                result = await api[action](id)
            } else {
                const endpoint = action === "install" ? "install" : "uninstall"
                const res = await fetch(`${base}/api/v1/system/browser-runtime/${endpoint}/${id}`, { method: "POST" })
                result = await res.json().catch(() => ({}))
                if (!res.ok) throw new Error(result?.detail || result?.error || `${id} ${action === "install" ? "安装" : "卸载"}失败`)
            }
            if (result?.success === false) throw new Error(result.error || "操作失败")
            toast({ title: action === "install" ? "浏览器安装检查完成" : "浏览器已卸载", description: result.output || id })
            await refreshBrowserRuntime()
        } catch (error: any) {
            toast({ variant: "destructive", title: action === "install" ? "安装失败" : "卸载失败", description: error?.message || String(error) })
        } finally { setBrowserAction(null) }
    }

    const changeProvider = async (id: string, action: "install" | "apply" | "uninstall", label: string) => {
        const key = `${action}:${id}`
        setProviderAction((prev) => ({ ...prev, [key]: true }))
        try {
            const endpoint =
                action === "install" ? `install/${id}`
                : action === "apply" ? `apply/${id}`
                : `provider/${id}/uninstall`
            const res = await fetch(`${base}/api/v1/system/browser-runtime/${endpoint}`, { method: "POST" })
            const result = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(result?.detail || result?.error || `${label} ${action === "install" ? "下载" : action === "apply" ? "应用" : "卸载"}失败`)
            if (result?.success === false) throw new Error(result.error || "操作失败")
            const verb = action === "install" ? "下载" : action === "apply" ? "应用" : "卸载"
            toast({ title: `${label} ${verb}完成`, description: result.output || id })
            await refreshBrowserRuntime()
        } catch (error: any) {
            const verb = action === "install" ? "下载失败" : action === "apply" ? "应用失败" : "卸载失败"
            toast({ variant: "destructive", title: `${label} ${verb}`, description: error?.message || String(error) })
        } finally { setProviderAction((prev) => ({ ...prev, [key]: false })) }
    }

    const [chromeOpening, setChromeOpening] = useState(false)
    const [chromeDesktop, setChromeDesktop] = useState<string | null>(null)
    const openChrome = async () => {
        setChromeOpening(true)
        try {
            const response = await fetch(`${base}/api/v1/tool-catalog/open_google_chrome_linux`, {method:"POST",headers:{"Content-Type":"application/json"},body:"{}"})
            const value = await response.json()
            const result = value.result
            if (!response.ok || !result?.success) throw Error(result?.error || "Chrome 启动失败")
            setChromeDesktop(result.desktop_url || null)
            toast({title:"Chrome 已在原 VNC 桌面打开",description:"未切换平台偏好，未复制账号。"})
        } catch (error) { toast({variant:"destructive",title:"启动失败",description:error instanceof Error ? error.message : "请求失败"}) }
        finally { setChromeOpening(false) }
    }

    const renderBrowserTools = () => {
        const providers = (browserRuntime?.providerRegistry?.providers || []).filter(
            (p: any) => p?.installable && p?.userSelectable && p?.compatible && p?.id !== "persona"
        )
        return (
            <div className="space-y-6">
                <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                    {BROWSER_COMPONENTS.map((browser) => {
                        const state = browserRuntime?.browsers?.[browser.id] || browserRuntime?.runtimes?.[browser.id]
                        const installed = Boolean(state?.installed)
                        const busy = browserAction?.endsWith(`:${browser.id}`)
                        return <Card key={browser.id} className="border-border/70 bg-card/40">
                            <CardHeader className="pb-3"><div className="flex items-center justify-between gap-3"><CardTitle className="text-base">{browser.name}</CardTitle><Badge variant="outline" className={installed ? "border-emerald-500/50 text-emerald-300" : "text-muted-foreground"}>{installed ? "已安装" : "未安装"}</Badge></div></CardHeader>
                            <CardContent className="space-y-3"><p className="text-sm text-muted-foreground">{browser.description}</p><p className="text-xs text-muted-foreground">{browser.platform}</p><div className="flex gap-2"><Button size="sm" className="rounded-lg" onClick={() => void changeBrowser(browser.id, "install")} disabled={Boolean(browserAction)}>{busy && browserAction?.startsWith("install") ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Download className="mr-1.5 h-3.5 w-3.5" />}{installed ? "检查安装" : "安装"}</Button><Button size="sm" variant="destructive" className="rounded-lg" onClick={() => void changeBrowser(browser.id, "uninstall")} disabled={Boolean(browserAction) || !installed}><Trash2 className="mr-1.5 h-3.5 w-3.5" />卸载</Button></div>{state?.path && <code className="block truncate text-[10px] text-muted-foreground">{state.path}</code>}</CardContent>
                        </Card>
                    })}
                </div>

                <Card className="border-border/70 bg-card/40">
                    <CardHeader className="pb-3">
                        <div className="flex items-center justify-between gap-3">
                            <CardTitle className="text-base">浏览器资源</CardTitle>
                            <Badge variant="outline" className="text-muted-foreground">下载 / 应用 / 卸载</Badge>
                        </div>
                        <p className="text-xs text-muted-foreground">管理动态浏览器资源包；下载后到设置页的「浏览器管理」中选取使用。</p>
                    </CardHeader>
                    <CardContent className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                        {providers.length === 0 ? (
                            <div className="col-span-full rounded-xl border border-dashed border-border/70 bg-card/20 p-4 text-sm text-muted-foreground">
                                暂无可用浏览器资源包
                            </div>
                        ) : providers.map((provider: any) => {
                            const installed = Boolean(provider?.installed)
                            const active = Boolean(provider?.active)
                            const experimental = Boolean(provider?.experimental)
                            const busy = Object.keys(providerAction).some((k) => providerAction[k] && k.endsWith(`:${provider.id}`))
                            return (
                                <div key={provider.id} className={experimental ? "rounded-xl border border-amber-500/40 bg-card p-4" : "rounded-xl border border-border/70 bg-card p-4"}>
                                    {provider.id === "google-chrome-linux" && <div className="mb-3 space-y-2"><p className="text-xs text-muted-foreground">Google 官方下载到项目组件目录；与 Firefox 并存，不默认切换。使用原有 VNC，不创建新项目。</p><Button size="sm" variant="outline" disabled={!installed || chromeOpening || busy} onClick={() => void openChrome()}>{chromeOpening ? "正在打开…" : "启动 Chrome"}</Button>{chromeDesktop && <a className="ml-3 text-sm underline" href={chromeDesktop} target="_blank" rel="noopener noreferrer">打开原 VNC 桌面</a>}</div>}
                                    <div className="flex flex-wrap items-center justify-between gap-3">
                                        <div className="font-medium text-foreground">{provider.name}</div>
                                        <div className="flex flex-wrap gap-1.5">
                                            {(provider.labels || []).map((label: string) => <Badge key={label} variant="outline" className={experimental ? "border-amber-500/50 text-amber-400" : undefined}>{label}</Badge>)}
                                            <Badge variant="outline">{active ? "应用中" : installed ? "已下载" : "未下载"}</Badge>
                                        </div>
                                    </div>
                                    <p className="mt-3 text-xs text-muted-foreground">不会自动下载；下载、应用和卸载均由用户手动操作，切换只影响之后创建的浏览器会话。</p>
                                    <div className="mt-4 flex flex-wrap gap-2">
                                        <Button size="sm" className="rounded-lg flex-1" onClick={() => void changeProvider(provider.id, "install", provider.name)} disabled={busy}>
                                            {providerAction[`install:${provider.id}`] ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Download className="mr-1.5 h-3.5 w-3.5" />}
                                            {providerAction[`install:${provider.id}`] ? "下载中…" : installed ? "检查新版本" : "下载"}
                                        </Button>
                                        <Button size="sm" className="rounded-lg" variant="secondary" onClick={() => void changeProvider(provider.id, "apply", provider.name)} disabled={busy || !installed || active}>
                                            {providerAction[`apply:${provider.id}`] ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : null}
                                            {active ? "应用中" : "应用"}
                                        </Button>
                                        <Button size="sm" className="rounded-lg" variant="destructive" onClick={() => void changeProvider(provider.id, "uninstall", provider.name)} disabled={busy || !installed}>
                                            {providerAction[`uninstall:${provider.id}`] ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Trash2 className="mr-1.5 h-3.5 w-3.5" />}
                                            卸载
                                        </Button>
                                    </div>
                                </div>
                            )
                        })}
                    </CardContent>
                </Card>
            </div>
        )
    }

    const { data, isLoading, refetch } = useQuery({
        queryKey: ["tools"],
        queryFn: async () => {
            const res = await fetch("/api/v1/tools")
            return res.json()
        }
    })

    const installMutation = useMutation({
        mutationFn: async (id: string) => {
            const res = await fetch(`/api/v1/tools/${id}/install`, { method: "POST" })
            const data = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(data?.detail || data?.error || "安装失败")
            return data
        },
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ["tools"] })
            toast({ title: "安装完成", description: data.result?.message })
        },
        onError: (err: any) => {
            toast({ variant: "destructive", title: "安装失败", description: err.message })
        }
    })

    const uninstallMutation = useMutation({
        mutationFn: async (id: string) => {
            const res = await fetch(`/api/v1/tools/${id}/uninstall`, { method: "POST" })
            const data = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(data?.detail || data?.error || "卸载失败")
            return data
        },
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ["tools"] })
            toast({ title: "已卸载", description: data.result?.message })
        },
        onError: (err: any) => {
            toast({ variant: "destructive", title: "卸载失败", description: err.message })
        }
    })

    const launchMutation = useMutation({
        mutationFn: async (id: string) => {
            const res = await fetch(`/api/v1/tools/${id}/launch`, { method: "POST" })
            const data = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(data?.detail || data?.error || "打开失败")
            return data
        },
        onSuccess: (data) => {
            toast({ title: "已打开", description: data.result?.message })
        },
        onError: (err: any) => {
            toast({ variant: "destructive", title: "打开失败", description: err.message })
        }
    })

    const buildMutation = useMutation({
        mutationFn: async (id: string) => {
            const res = await fetch(`/api/v1/tools/${id}/build`, { method: "POST" })
            const data = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(data?.detail || data?.error || "构建失败")
            return data
        },
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ["tools"] })
            toast({ title: "构建完成", description: data.result?.message })
        },
        onError: (err: any) => {
            toast({ variant: "destructive", title: "构建失败", description: err.message })
        }
    })

    const toggleSkillMutation = useMutation({
        mutationFn: async ({ id, enabled }: { id: string; enabled: boolean }) => {
            const res = await fetch(`/api/v1/tools/${id}/toggle`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ enabled }),
            })
            const data = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(data?.detail || data?.error || "操作失败")
            return data
        },
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ["tools"] })
            toast({ title: data.result?.message || "已更新" })
        },
        onError: (err: any) => {
            toast({ variant: "destructive", title: "操作失败", description: err.message })
        }
    })

    const [category, setCategory] = useState<string>("all")
    const tools: DevTool[] = useMemo(() => data?.result?.tools || [], [data?.result?.tools])
    const visibleTools = useMemo(
        () => (category === "all" ? tools : tools.filter((t) => t.type === category)),
        [tools, category]
    )
    const skillGroups = useMemo(() => {
        const groups: Record<string, DevTool[]> = {}
        for (const t of visibleTools) {
            if (t.type !== "skill") continue
            const cat = t.category || "未分类"
            ;(groups[cat] = groups[cat] || []).push(t)
        }
        return Object.entries(groups)
    }, [visibleTools])

    const renderToolCard = (tool: DevTool) => {
        const meta = TYPE_META[tool.type] || TYPE_META.component
        const TypeIcon = meta.icon
        const installing = installMutation.isPending && installMutation.variables === tool.id
        const isSkill = tool.type === "skill"
        const enabled = tool.enabled !== false
        return (
            <Card key={tool.id} className="bg-card/40 border-border/70">
                <CardHeader className="flex flex-row items-start justify-between space-y-0 pb-2">
                    <div className="flex items-start gap-3">
                        <div className={cn("rounded-lg p-2 border", meta.color)}>
                            <TypeIcon className="h-5 w-5" />
                        </div>
                        <div>
                            <CardTitle className="text-base">{tool.name}</CardTitle>
                            <p className="text-xs text-muted-foreground mt-0.5">{tool.description}</p>
                            {tool.note && (
                                <p className="text-[11px] text-muted-foreground/70 mt-1 leading-relaxed">{tool.note}</p>
                            )}
                        </div>
                    </div>
                    <Badge
                        variant="secondary"
                        className={cn("text-xs shrink-0",
                            isSkill ? (enabled ? "bg-black text-white border-border" : "bg-muted text-muted-foreground")
                                : (tool.installed ? "bg-black text-white border-border" : "bg-muted text-muted-foreground"))}
                    >
                        {isSkill ? (enabled ? "已启用" : "已停用") : (tool.installed ? "已安装" : "未安装")}
                    </Badge>
                </CardHeader>
                <CardContent>
                    <div className="flex flex-col gap-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                            <Badge variant="outline" className={cn("text-xs", meta.color)}>
                                {meta.label}
                            </Badge>
                            {tool.install_path && (
                                <code className="font-mono text-[10px]">{tool.install_path}</code>
                            )}
                        </div>
                        <div className="flex flex-wrap gap-2">
                            {!isSkill && tool.install_url && (
                                <a href={tool.install_url} target="_blank" rel="noreferrer" className="inline-flex">
                                    <Button size="sm" variant="secondary" className="h-8 rounded-lg text-xs bg-foreground/10">
                                        <ExternalLink className="mr-1.5 h-3.5 w-3.5" />
                                        安装链接
                                    </Button>
                                </a>
                            )}
                            {isSkill ? (
                                <Button
                                    size="sm"
                                    className="h-8 rounded-lg text-xs"
                                    onClick={() => toggleSkillMutation.mutate({ id: tool.id, enabled: !enabled })}
                                    disabled={toggleSkillMutation.isPending}
                                >
                                    {toggleSkillMutation.isPending && toggleSkillMutation.variables?.id === tool.id ? (
                                        <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                    ) : (
                                        <Power className="mr-1.5 h-3.5 w-3.5" />
                                    )}
                                    {toggleSkillMutation.isPending && toggleSkillMutation.variables?.id === tool.id
                                        ? "切换中..."
                                        : enabled ? "停用" : "启用"}
                                </Button>
                            ) : tool.installed ? (
                                <>
                                    {tool.launchable && (
                                        <Button
                                            size="sm"
                                            className="h-8 rounded-lg text-xs"
                                            onClick={() => launchMutation.mutate(tool.id)}
                                            disabled={launchMutation.isPending}
                                        >
                                            {launchMutation.isPending && launchMutation.variables === tool.id ? (
                                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                            ) : (
                                                <ExternalLink className="mr-1.5 h-3.5 w-3.5" />
                                            )}
                                            {launchMutation.isPending && launchMutation.variables === tool.id ? "打开中..." : "打开"}
                                        </Button>
                                    )}
                                    {tool.buildable && (
                                        <Button
                                            size="sm"
                                            className="h-8 rounded-lg text-xs"
                                            onClick={() => buildMutation.mutate(tool.id)}
                                            disabled={buildMutation.isPending}
                                        >
                                            {buildMutation.isPending && buildMutation.variables === tool.id ? (
                                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                            ) : (
                                                <Hammer className="mr-1.5 h-3.5 w-3.5" />
                                            )}
                                            {buildMutation.isPending && buildMutation.variables === tool.id
                                                ? "构建中..."
                                                : tool.id === "persona-studio"
                                                    ? "构建 Dashboard"
                                                    : "构建"}
                                        </Button>
                                    )}
                                    <Button
                                        size="sm"
                                        variant="destructive"
                                        className="h-8 rounded-lg text-xs"
                                        onClick={() => uninstallMutation.mutate(tool.id)}
                                        disabled={uninstallMutation.isPending}
                                    >
                                        <Trash2 className="mr-1.5 h-3.5 w-3.5" />
                                        卸载
                                    </Button>
                                </>
                            ) : (
                                <Button
                                    size="sm"
                                    className="h-8 rounded-lg text-xs"
                                    onClick={() => installMutation.mutate(tool.id)}
                                    disabled={installing}
                                >
                                    {installing ? (
                                        <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                    ) : (
                                        <Download className="mr-1.5 h-3.5 w-3.5" />
                                    )}
                                    {installing ? "安装中..." : "一键安装"}
                                </Button>
                            )}
                        </div>
                    </div>
                </CardContent>
            </Card>
        )
    }

    return (
        <div className="space-y-8 px-4 py-4 md:px-6 md:py-6">
            <PageHeader
                title="开发者工具"
                description="按 Skill / MCP / 插件 / 组件 分类管理开发工具，可一键安装、构建、打开或卸载"
                actions={
                    <Button
                        variant="outline"
                        className="rounded-xl border-border/70 bg-black hover:bg-accent/50"
                        onClick={() => {
                            refetch()
                            void refreshBrowserRuntime()
                            setHermesRefreshKey((k) => k + 1)
                        }}
                    >
                        <RefreshCcw className="mr-2 h-4 w-4" />
                        刷新
                    </Button>
                }
            />

            <div className="flex flex-wrap items-center gap-2">
                {CATEGORY_TABS.map((tab) => (
                    <button
                        key={tab.key}
                        onClick={() => setCategory(tab.key)}
                        className={cn(
                            "rounded-xl border px-3 py-1.5 text-sm transition",
                            category === tab.key
                                ? "border-border/80 bg-black text-foreground"
                                : "border-border/70 bg-card/40 text-muted-foreground hover:bg-accent/40"
                        )}
                    >
                        {tab.label}
                    </button>
                ))}
            </div>

            {isLoading && (
                <div className="py-12 text-center text-muted-foreground text-sm">
                    <Loader2 className="h-6 w-6 animate-spin mx-auto mb-2" />
                    加载工具列表...
                </div>
            )}

            {!isLoading && category === "skill" && skillGroups.length > 0 && (
                <div className="space-y-8">
                    {skillGroups.map(([cat, skills]) => (
                        <div key={cat} className="space-y-3">
                            <h3 className="text-sm font-semibold text-foreground">{cat}</h3>
                            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                                {skills.map(renderToolCard)}
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {!isLoading && category === "catalog" && <CatalogToolsSection />}

            {!isLoading && category === "browser" && renderBrowserTools()}

            {!isLoading && category === "mcp" && (
                <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                    <McpPanel baseUrl={base} refreshKey={hermesRefreshKey} toast={toast} />
                    {visibleTools.map(renderToolCard)}
                </div>
            )}

            {!isLoading && category === "plugin" && (
                <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                    <PluginPanel baseUrl={base} refreshKey={hermesRefreshKey} toast={toast} />
                    {visibleTools.map(renderToolCard)}
                </div>
            )}

            {!isLoading && category !== "skill" && category !== "catalog" && category !== "mcp" && category !== "plugin" && category !== "browser" && (
                <DevToolsGrid visibleTools={visibleTools} renderToolCard={renderToolCard} />
            )}

            {!isLoading && category === "skill" && skillGroups.length === 0 && (
                <div className="rounded-xl border border-border/70 bg-card/40 py-12 text-center text-muted-foreground">
                    暂无可用技能
                </div>
            )}
        </div>
    )
}
