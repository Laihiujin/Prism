import { CreatorPublishModule } from "@/components/publish/creator-publish-module"
import { Label } from "@/components/ui/label"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { MapPin, Link, Gamepad2, Smartphone, FileText, ImageIcon, Sparkles, CalendarClock, Music2, X } from "lucide-react"
import { Switch } from "@/components/ui/switch"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { useEffect, useState } from "react"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogClose } from "@/components/ui/dialog"
import { ScrollArea } from "@/components/ui/scroll-area"
import { cn } from "@/lib/utils"
import { backendBaseUrl } from "@/lib/env"

// 发布内容形态：视频 / 图文（图片笔记）
export type PublishContentKind = "video" | "note"
export const CONTENT_KINDS: { value: PublishContentKind; label: string; hint: string }[] = [
    { value: "video", label: "视频", hint: "上传单个视频素材" },
    { value: "note", label: "图文/笔记", hint: "上传多张图片（需先在素材库添加图片素材）" },
]

/**
 * 内容形态切换条：写入 platformSettings.<platform>.contentKind。
 * 支持图文的平台(kindSupported)展示切换；否则固定 video。
 */
function ContentKindSwitch({
    data,
    onChange,
    platform,
    kindSupported = false,
    onKindChange,
}: {
    data: any
    onChange: (data: any) => void
    platform: string
    kindSupported?: boolean
    onKindChange?: (kind: PublishContentKind) => void
}) {
    const [kind, setKind] = usePlatformField(data, onChange, platform, "contentKind", "video" as PublishContentKind)
    if (!kindSupported) return null
    const segBtn = (active: boolean) => cn(
        "flex-1 px-2 py-1.5 text-xs rounded-md border transition-all",
        active ? "bg-foreground text-background border-foreground"
               : "text-muted-foreground border-border/70 hover:bg-accent/40 hover:text-foreground"
    )
    return (
        <div className="space-y-2">
            <Label className="text-xs text-muted-foreground">内容形态</Label>
            <div className="flex gap-2">
                {CONTENT_KINDS.map(opt => (
                    <button
                        key={opt.value}
                        type="button"
                        className={segBtn(kind === opt.value)}
                        onClick={() => {
                            setKind(opt.value)
                            onKindChange?.(opt.value)
                        }}
                    >
                        {opt.label}
                    </button>
                ))}
            </div>
            <p className="text-[10px] text-foreground/40">
                {CONTENT_KINDS.find(k => k.value === kind)?.hint}
            </p>
        </div>
    )
}

export { ContentKindSwitch }

interface ConfigProps {
    data: any
    onChange: (data: any) => void
}

/**
 * 读取/写入某平台在 `data.platformSettings.<platform>` 下的一个配置字段。
 * 让各平台配置面板成为受控组件，值持久化到 Plan 并随发布 payload 提交。
 */
function usePlatformField(data: any, onChange: (data: any) => void, platform: string, key: string, initial: any) {
    const value = data?.platformSettings?.[platform]?.[key] ?? initial
    const setValue = (v: any) => {
        const settings = data?.platformSettings || {}
        onChange({
            platformSettings: {
                ...settings,
                [platform]: { ...(settings[platform] || {}), [key]: v },
            },
        })
    }
    return [value, setValue] as const
}

// 抖音、B站默认只存草稿；打开配置时写入，确保提交时后端能读到。
function useSaveAsDraft(data: any, onChange: (data: any) => void, platform: string, supported = true) {
    const [saveAsDraft, setSaveAsDraft] = usePlatformField(data, onChange, platform, "save_as_draft", true)
    const stored = data?.platformSettings?.[platform]?.save_as_draft
    useEffect(() => {
        if (supported && stored === undefined) setSaveAsDraft(true)
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [stored])
    return [saveAsDraft, setSaveAsDraft] as const
}

function SaveAsDraftSwitch({ checked, onChange, hint }: { checked: boolean; onChange: (value: boolean) => void; hint: string }) {
    return (
        <div className="space-y-1 rounded-lg border border-border/70 bg-card/20 px-3 py-2">
            <div className="flex items-center justify-between">
                <Label className="text-xs text-muted-foreground">只存草稿，不发布</Label>
                <Switch checked={checked} onCheckedChange={onChange} />
            </div>
            <p className="text-[10px] text-foreground/40">{checked ? hint : "已关闭：提交后会真实发布。"}</p>
        </div>
    )
}

function CoverPathUpload({ id, label, value, onChange }: { id: string; label: string; value: string; onChange: (path: string) => void }) {
    const [uploading, setUploading] = useState(false)
    const [error, setError] = useState("")
    return (
        <div className="space-y-1">
            <Label htmlFor={id} className="text-xs text-muted-foreground">{label}</Label>
            <Input
                id={id}
                type="file"
                accept="image/png,image/jpeg"
                disabled={uploading}
                className="bg-card/20 border-border/70 text-xs"
                onChange={async e => {
                    const file = e.target.files?.[0]
                    if (!file) return
                    setUploading(true)
                    setError("")
                    try {
                        const body = new FormData()
                        body.append("file", file)
                        const response = await fetch(`${backendBaseUrl}/api/v1/files/upload`, { method: "POST", body })
                        const result = await response.json()
                        if (!response.ok || !result.data?.saved_path) throw new Error(result.detail || "封面上传失败")
                        onChange(result.data.saved_path)
                    } catch (uploadError) {
                        setError(uploadError instanceof Error ? uploadError.message : "封面上传失败")
                    } finally {
                        setUploading(false)
                    }
                }}
            />
            {uploading && <p className="text-[10px] text-foreground/40">正在上传…</p>}
            {value && !uploading && <p className="text-[10px] text-foreground/40">已选择封面</p>}
            {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
        </div>
    )
}

// 挂载对象（小程序/游戏/应用/公众号文章）。真实列表在平台发布页联想产生，
// 前端只采集结构化输入：名称（搜索词）+ 类型 + 可选链接（抖音支持直接粘贴链接）。
interface MountableItem {
    id: string
    name: string
    type: string
    url?: string
    description?: string
}

// 挂载对话框：真实化输入（无 demo/mock 候选）。
// 平台发布页的挂载候选是账号维度的实时数据（需登录态联想/弹窗），前端无法离线枚举，
// 因此对话框让用户填「名称/链接」→ 发布时由 uploader 在页面搜索/粘贴。
function MiniProgramDialog({ onSelect, platform = "douyin" }: { onSelect: (item: MountableItem) => void, platform?: string }) {
    const [name, setName] = useState("")
    const [type, setType] = useState("小程序")
    const [url, setUrl] = useState("")
    const [open, setOpen] = useState(false)

    const reset = () => { setName(""); setType("小程序"); setUrl("") }

    const submit = () => {
        const n = name.trim()
        if (!n || (platform === "douyin" && type === "小程序" && !url.trim())) return
        onSelect({
            id: `mount-${platform}-${Date.now()}`,
            name: n,
            type,
            url: url.trim() || undefined,
        })
        reset()
        setOpen(false)
    }

    // 平台相关类型标签（抖音挂载对象真实下拉：小程序 / 游戏 / 应用）
    const typeOptions = platform === "bilibili"
        ? ["游戏"]
        : platform === "douyin" ? ["小程序", "影视演艺", "标记万物"] : ["小程序", "游戏", "应用"]

    return (
        <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) reset() }}>
            <DialogTrigger asChild>
                <Button variant="outline" className="w-full justify-start text-muted-foreground border-border/70 bg-card/20 h-9 hover:bg-accent/40 hover:text-foreground">
                    <Gamepad2 className="w-3 h-3 mr-2" />
                    <span className="text-xs">添加标签（小程序/影视演艺/标记万物）</span>
                </Button>
            </DialogTrigger>
            <DialogContent className="rounded-none border-border bg-black text-foreground shadow-2xl">
                <DialogHeader>
                    <DialogTitle>添加挂载内容</DialogTitle>
                </DialogHeader>

                <div className="space-y-4">
                    {/* 类型 */}
                    <div className="space-y-2">
                        <Label className="text-xs text-muted-foreground">类型</Label>
                        <div className="flex flex-wrap gap-2">
                            {typeOptions.map((t) => (
                                <button
                                    key={t}
                                    type="button"
                                    aria-pressed={type === t}
                                    onClick={() => setType(t)}
                                    className={cn(
                                        "cursor-pointer border px-3 py-1 text-xs transition-colors",
                                        type === t
                                            ? "border-foreground bg-foreground text-background"
                                            : "border-border/70 bg-black text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                                    )}
                                >
                                    {t}
                                </button>
                            ))}
                        </div>
                    </div>

                    {/* 名称/搜索词 */}
                    <div className="space-y-2">
                        <Label className="text-xs text-muted-foreground">名称/搜索关键词 *</Label>
                        <Input
                            autoFocus
                            value={name}
                            onChange={(e) => setName(e.target.value)}
                            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); submit() } }}
                            placeholder="输入要挂载的内容名称（发布时在页面联想点选）"
                            className="rounded-none bg-black border-border text-foreground placeholder:text-muted-foreground"
                        />
                        <p className="text-[10px] text-foreground/35 leading-4">
                            抖音发布时在「添加标签 → 小程序」中搜索该名称并点选首个匹配项；
                            小程序请填写链接；影视演艺与标记万物按名称匹配。候选不存在或资格不足时停止发布。
                        </p>
                    </div>

                    {/* 链接（可选，抖音支持直贴） */}
                    <div className="space-y-2">
                        <Label className="text-xs text-muted-foreground">
                            小程序链接（抖音小程序必填）
                            <span className="ml-1 text-[10px] text-foreground/30 font-normal">选择小程序时必填</span>
                        </Label>
                        <Input
                            value={url}
                            onChange={(e) => setUrl(e.target.value)}
                            placeholder="粘贴抖音小程序链接（如 sslocal://xxx）"
                            className="rounded-none bg-black border-border text-foreground placeholder:text-muted-foreground"
                        />
                    </div>

                    <div className="flex justify-end gap-2 pt-2">
                        <Button variant="outline" className="border-border/70" onClick={() => setOpen(false)}>
                            取消
                        </Button>
                        <Button onClick={submit} disabled={!name.trim() || (platform === "douyin" && type === "小程序" && !url.trim())}>
                            添加
                        </Button>
                    </div>
                </div>
            </DialogContent>
        </Dialog>
    )
}

// POI地点选择对话框
function POIDialog({ onSelect }: { onSelect: (poi: any) => void }) {
    const [search, setSearch] = useState("")
    const [pois, setPois] = useState<any[]>([])
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState("")

    useEffect(() => {
        const query = search.trim()
        if (!query) {
            setPois([])
            setError("")
            return
        }
        const controller = new AbortController()
        const timer = window.setTimeout(async () => {
            setLoading(true)
            setError("")
            try {
                const response = await fetch(
                    `https://nominatim.openstreetmap.org/search?format=jsonv2&limit=10&accept-language=zh-CN&q=${encodeURIComponent(query)}`,
                    { signal: controller.signal, headers: { Accept: "application/json" } }
                )
                if (!response.ok) throw new Error("地址搜索服务暂不可用")
                const results = await response.json()
                setPois(results.map((item: any) => ({
                    id: item.place_id,
                    name: item.name || item.display_name.split(",")[0],
                    address: item.display_name,
                    lat: item.lat,
                    lng: item.lon,
                })))
            } catch (cause) {
                if ((cause as Error).name !== "AbortError") setError("地址搜索失败，请稍后重试")
            } finally {
                setLoading(false)
            }
        }, 350)
        return () => { window.clearTimeout(timer); controller.abort() }
    }, [search])

    return (
        <Dialog>
            <DialogTrigger asChild>
                <Button variant="outline" className="w-full justify-start text-muted-foreground border-border/70 bg-card/20 h-9 hover:bg-accent/40 hover:text-foreground">
                    <MapPin className="w-3 h-3 mr-2" />
                    <span className="text-xs">添加位置信息</span>
                </Button>
            </DialogTrigger>
            <DialogContent className="rounded-none border-border bg-black text-foreground shadow-2xl">
                <DialogHeader>
                    <DialogTitle>选择地点</DialogTitle>
                </DialogHeader>
                <Input
                    placeholder="搜索地点..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    className="rounded-none bg-black border-border text-foreground placeholder:text-muted-foreground"
                />
                <ScrollArea className="h-[300px]">
                    <div className="space-y-2">
                        {loading && <div className="py-8 text-center text-sm text-muted-foreground">正在搜索地址…</div>}
                        {!loading && error && <div className="py-8 text-center text-sm text-red-400">{error}</div>}
                        {!loading && !error && !search.trim() && <div className="py-8 text-center text-sm text-muted-foreground">输入地点或地址开始搜索</div>}
                        {!loading && !error && search.trim() && pois.length === 0 && <div className="py-8 text-center text-sm text-muted-foreground">没有找到匹配地址</div>}
                        {!loading && pois.map(poi => (
                                <div
                                    key={poi.id}
                                    onClick={() => onSelect(poi)}
                                    className="flex items-center gap-3 border border-border bg-black p-3 cursor-pointer transition-colors hover:bg-white/[0.06]"
                                >
                                    <MapPin className="w-5 h-5 text-foreground" />
                                    <div className="flex-1">
                                        <div className="text-sm font-medium">{poi.name}</div>
                                        <div className="text-xs text-muted-foreground">{poi.address}</div>
                                    </div>
                                </div>
                            ))}
                    </div>
                </ScrollArea>
            </DialogContent>
        </Dialog>
    )
}

export function DouyinConfig({ data, onChange, draftSupported = true }: ConfigProps & { draftSupported?: boolean }) {
    const [selectedMiniProgram, setSelectedMiniProgram] = usePlatformField(data, onChange, "douyin", "miniProgram", null as MountableItem | null)
    const [selectedPOI, setSelectedPOI] = usePlatformField(data, onChange, "douyin", "poi", null as any)
    const [coverOrientation, setCoverOrientation] = usePlatformField(data, onChange, "douyin", "coverOrientation", "landscape" as "landscape" | "portrait")
    const [useAIRandomCover, setUseAIRandomCover] = usePlatformField(data, onChange, "douyin", "useAIRandomCover", false)
    const [saveAsDraft, setSaveAsDraft] = useSaveAsDraft(data, onChange, "douyin", draftSupported)
    const [coverLandscape, setCoverLandscape] = usePlatformField(data, onChange, "douyin", "cover_landscape", "")
    const [coverPortrait, setCoverPortrait] = usePlatformField(data, onChange, "douyin", "cover_portrait", "")
    const [paidPrice, setPaidPrice] = usePlatformField(data, onChange, "douyin", "paid_price", "")
    const [paidTitle, setPaidTitle] = usePlatformField(data, onChange, "douyin", "paid_title", "")
    const [paidFreeTrial, setPaidFreeTrial] = usePlatformField(data, onChange, "douyin", "paid_free_trial", false)
    const [coverFile, setCoverFile] = usePlatformField(data, onChange, "douyin", "coverFile", "" as string)
    const [collection, setCollection] = usePlatformField(data, onChange, "douyin", "collection", "" as string)
    const [bgm, setBgm] = usePlatformField(data, onChange, "douyin", "bgm", "" as string)
    const [declaration, setDeclaration] = usePlatformField(data, onChange, "douyin", "declaration", "" as string)
    const [hotspot, setHotspot] = usePlatformField(data, onChange, "douyin", "hotspot", "" as string)
    const [whoCanSee, setWhoCanSee] = usePlatformField(data, onChange, "douyin", "whoCanSee", "公开" as string)
    const [savePermission, setSavePermission] = usePlatformField(data, onChange, "douyin", "savePermission", "允许" as "允许" | "不允许")
    const [coverUploading, setCoverUploading] = useState(false)
    const [coverError, setCoverError] = useState("")
    const [syncPlatforms, setSyncPlatforms] = usePlatformField(data, onChange, "douyin", "syncPlatforms", [] as string[])
    const [timing, setTiming] = usePlatformField(data, onChange, "douyin", "timing", "立即发布" as "立即发布" | "定时发布")
    const [publishDatetime, setPublishDatetime] = usePlatformField(data, onChange, "douyin", "publishDatetime", "" as string)

    // 自主声明选项 —— 文案须与抖音发布页「对作品内容添加声明」弹窗的真实单选项一致
    // （实测见 docs/douyin-publish-features.md §5.12：内容由AI生成/个人观点/转载信息/营销推广/虚构演绎/无需添加自主声明）。
    // 若此处文案与平台不匹配，set_self_declaration 会匹配不到 → 弹窗残留 → 发布按钮超时。
    const declarationOptions = [
        { key: "不涉及", label: "无需添加自主声明" },
        { key: "AI生成", label: "内容由AI生成" },
        { key: "个人观点", label: "内容为个人观点或见解" },
        { key: "转载", label: "内容为转载信息" },
        { key: "广告", label: "内容含营销推广信息" },
        { key: "演绎", label: "虚构演绎，仅供娱乐" },
    ]

    const segBtn = (active: boolean) => cn(
        "flex-1 px-2 py-1.5 text-xs rounded-md border transition-all",
        active ? "bg-foreground text-background border-foreground"
               : "text-muted-foreground border-border/70 hover:bg-accent/40 hover:text-foreground"
    )

    return (
        <div className="space-y-4 p-5 bg-card rounded-2xl border border-border/70 animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-foreground/80">抖音配置</h3>
                <Badge variant="outline" className="text-[10px] border-border text-white">抖音</Badge>
            </div>

            <CreatorPublishModule platform="douyin" selectedAccountIds={data?.accounts} />

            <div className="grid gap-4">
                {/* 挂载小程序/游戏/应用 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <Gamepad2 className="w-3 h-3" />
                        挂载内容
                    </Label>
                    <MiniProgramDialog onSelect={setSelectedMiniProgram} platform="douyin" />
                    {selectedMiniProgram && (
                        <div className="flex items-center gap-2 p-3 rounded-lg bg-gradient-to-r from-white/10 to-white/10 border border-border">
                            <Gamepad2 className="w-4 h-4 text-white shrink-0" />
                            <div className="flex-1 min-w-0">
                                <div className="text-xs font-medium text-foreground truncate">{selectedMiniProgram.name}</div>
                                {selectedMiniProgram.url && (
                                    <div className="text-[10px] text-muted-foreground truncate">{selectedMiniProgram.url}</div>
                                )}
                            </div>
                            <Badge variant="outline" className="text-[10px] shrink-0 border-border text-white">
                                {selectedMiniProgram.type}
                            </Badge>
                            <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 w-6 p-0 hover:bg-accent/50 shrink-0"
                                onClick={() => setSelectedMiniProgram(null)}
                            >
                                ×
                            </Button>
                        </div>
                    )}
                </div>

                {/* 添加地点 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <MapPin className="w-3 h-3" />
                        添加地点
                    </Label>
                    <Input value={selectedPOI?.name || ""} onChange={e => setSelectedPOI(e.target.value ? {name:e.target.value} : null)} placeholder="输入抖音发布页中的地点名称，发布时匹配候选" className="h-9 text-xs bg-card/20 border-border/70" />
                    {selectedPOI && (
                        <div className="flex items-center gap-2 p-3 rounded-lg bg-gradient-to-r from-white/10 to-white/10 border border-border">
                            <MapPin className="w-4 h-4 text-white" />
                            <div className="flex-1 min-w-0">
                                <div className="text-xs text-foreground truncate">{selectedPOI.name}</div>
                                <div className="text-[10px] text-muted-foreground truncate">{selectedPOI.address}</div>
                            </div>
                            <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 w-6 p-0 hover:bg-accent/50"
                                onClick={() => setSelectedPOI(null)}
                            >
                                ×
                            </Button>
                        </div>
                    )}
                </div>

                {draftSupported && (
                    <>
                        <SaveAsDraftSwitch checked={!!saveAsDraft} onChange={setSaveAsDraft} hint="点「暂存离开」后在同一账号状态的上传页「继续编辑」找回；不会发布。" />
                        <div className="space-y-2">
                            <CoverPathUpload id="douyin-cover-landscape" label="横封面 4:3" value={coverLandscape} onChange={setCoverLandscape} />
                            <CoverPathUpload id="douyin-cover-portrait" label="竖封面 3:4" value={coverPortrait} onChange={setCoverPortrait} />
                            <p className="text-[10px] text-foreground/40">两张都提供时分别上传；只在存草稿时生效。</p>
                        </div>
                        <div className="space-y-2 rounded-lg border border-border/70 bg-card/20 px-3 py-2">
                            <Label className="text-xs text-muted-foreground">付费视频（账号和视频有此项时生效）</Label>
                            <Input type="number" min={0} placeholder="售价（元），留空不开启" value={paidPrice} onChange={e => setPaidPrice(e.target.value)} className="bg-card/20 border-border/70 text-xs" />
                            <Input maxLength={28} placeholder="商品标题" value={paidTitle} onChange={e => setPaidTitle(e.target.value)} className="bg-card/20 border-border/70 text-xs" />
                            <div className="flex items-center justify-between">
                                <Label className="text-xs text-muted-foreground">有试看</Label>
                                <Switch checked={!!paidFreeTrial} onCheckedChange={setPaidFreeTrial} />
                            </div>
                            <p className="text-[10px] text-foreground/40">付费协议需你本人在抖音页面勾选；此项未实测。</p>
                        </div>
                    </>
                )}

                {/* 封面：横/竖 + 上传 + AI 智能推荐随机 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <ImageIcon className="w-3 h-3" />
                        封面
                    </Label>
                    <div className="flex gap-2">
                        <button className={segBtn(coverOrientation === "landscape")} onClick={() => setCoverOrientation("landscape")}>
                            横封面 4:3
                        </button>
                        <button className={segBtn(coverOrientation === "portrait")} onClick={() => setCoverOrientation("portrait")}>
                            竖封面 3:4
                        </button>
                    </div>
                    <div className="flex items-center justify-between rounded-lg border border-border/70 bg-card/20 px-3 py-2">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                            <Sparkles className="w-3 h-3 text-primary" />
                            AI 智能推荐封面（随机）
                        </div>
                        <Switch checked={useAIRandomCover} onCheckedChange={setUseAIRandomCover} />
                    </div>
                    <input
                        type="file"
                        accept="image/*"
                        id="douyin-cover-upload"
                        className="hidden"
                        disabled={coverUploading}
                        onChange={async e => {
                            const file = e.target.files?.[0]
                            if (!file) return
                            setCoverUploading(true)
                            setCoverError("")
                            try {
                                const body = new FormData()
                                body.append("file", file)
                                const response = await fetch(`${backendBaseUrl}/api/v1/files/upload`, { method: "POST", body })
                                const result = await response.json()
                                if (!response.ok || !result.data?.saved_path) throw new Error(result.detail || "封面上传失败")
                                setCoverFile(result.data.saved_path)
                            } catch (error) {
                                setCoverError(error instanceof Error ? error.message : "封面上传失败")
                            } finally {
                                setCoverUploading(false)
                                e.target.value = ""
                            }
                        }}
                    />
                    <label
                        htmlFor="douyin-cover-upload"
                        className="inline-flex items-center justify-center gap-2 w-full h-9 px-3 text-xs rounded-md border border-border/70 bg-card/20 text-muted-foreground hover:bg-accent/40 hover:text-foreground cursor-pointer transition-all"
                    >
                        <ImageIcon className="w-3 h-3" />
                        {coverUploading ? "正在上传封面…" : coverFile ? "更换已上传封面" : "上传封面图片"}
                    </label>
                    {coverError && <p role="alert" className="text-xs text-red-400">{coverError}</p>}
                    {coverFile && <Button type="button" variant="ghost" size="sm" onClick={() => setCoverFile("")}>移除自定义封面</Button>}
                </div>

                {/* 合集 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <FileText className="w-3 h-3" />
                        合集
                    </Label>
                    <Input value={collection} onChange={e => setCollection(e.target.value)} placeholder="输入账号已有的合集名称，留空不加入" className="h-9 text-xs bg-card/20 border-border/70" />
                </div>

                {/* BGM / 音乐（图集/图文可选） */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <Music2 className="w-3 h-3" />
                        BGM 音乐
                        <span className="text-[10px] text-foreground/30 font-normal">（图集/图文可选，抖音发布页内搜索应用）</span>
                    </Label>
                    <div className="flex items-center gap-2">
                        <Input
                            value={bgm}
                            onChange={(e) => setBgm(e.target.value)}
                            placeholder="输入音乐名，如：晴天"
                            className="h-9 text-xs bg-card/20 border-border/70 flex-1"
                        />
                        {bgm && (
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                className="h-8 w-8 p-0 text-muted-foreground hover:text-foreground shrink-0"
                                onClick={() => setBgm("")}
                            >
                                <X className="w-3.5 h-3.5" />
                            </Button>
                        )}
                    </div>
                </div>

                {/* 自主声明：弹窗单选 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <FileText className="w-3 h-3" />
                        自主声明
                    </Label>
                    <Dialog>
                        <DialogTrigger asChild>
                            <Button variant="outline" className="w-full justify-start text-muted-foreground border-border/70 bg-card/20 h-9 hover:bg-accent/40 hover:text-foreground">
                                <span className="text-xs">{declaration || "请选择自主声明"}</span>
                            </Button>
                        </DialogTrigger>
                        <DialogContent className="rounded-none bg-black border-border/70 text-foreground">
                            <DialogHeader>
                                <DialogTitle>对作品内容添加声明</DialogTitle>
                            </DialogHeader>
                            <div className="space-y-2 mt-2">
                                {declarationOptions.map(opt => (
                                    <div
                                        key={opt.key}
                                        onClick={() => setDeclaration(opt.label)}
                                        className={cn(
                                            "flex items-center gap-3 p-3 rounded-lg border cursor-pointer transition-all",
                                            declaration === opt.label
                                                ? "border-foreground bg-accent/40"
                                                : "border-border/70 bg-black hover:bg-white/[0.06]"
                                        )}
                                    >
                                        <span className={cn(
                                            "w-4 h-4 rounded-full border flex items-center justify-center text-[9px]",
                                            declaration === opt.label ? "border-foreground bg-foreground text-background" : "border-border"
                                        )}>
                                            {declaration === opt.label ? "✓" : ""}
                                        </span>
                                        <span className="text-sm">{opt.label}</span>
                                    </div>
                                ))}
                            </div>
                            <DialogClose asChild>
                                <Button className="w-full mt-3">确定</Button>
                            </DialogClose>
                        </DialogContent>
                    </Dialog>
                </div>

                {/* 关联热点 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <Link className="w-3 h-3" />
                        关联热点
                    </Label>
                    <Input
                        placeholder="点击输入热点词"
                        value={hotspot}
                        onChange={e => setHotspot(e.target.value)}
                        className="bg-card/20 border-border/70 h-9 text-xs"
                    />
                </div>

                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">同时发布到</Label>
                    {["番茄小说", "红果短剧"].map(platform => <div key={platform} className="flex items-center justify-between gap-3">
                        <Label htmlFor={`douyin-sync-${platform}`} className="text-xs">{platform}</Label>
                        <Switch id={`douyin-sync-${platform}`} checked={syncPlatforms.includes(platform)} onCheckedChange={checked => setSyncPlatforms(checked ? [...syncPlatforms, platform] : syncPlatforms.filter((value: string) => value !== platform))} />
                    </div>)}
                    <p className="text-[10px] text-muted-foreground">留空不同时发布；不保存为账号下次发布的默认选择。</p>
                </div>

                {/* 谁可以看 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">谁可以看</Label>
                    <div className="flex gap-2">
                        {["公开", "好友可见", "仅自己可见"].map(opt => (
                            <button key={opt} className={segBtn(whoCanSee === opt)} onClick={() => setWhoCanSee(opt)}>
                                {opt}
                            </button>
                        ))}
                    </div>
                </div>

                {/* 保存权限 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">保存权限</Label>
                    <div className="flex items-center justify-between rounded-lg border border-border/70 bg-card/20 px-3 py-2">
                        <span className="text-xs text-muted-foreground">允许他人保存作品</span>
                        <Switch checked={savePermission === "允许"} onCheckedChange={v => setSavePermission(v ? "允许" : "不允许")} />
                    </div>
                </div>

                {/* 发布时间 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <CalendarClock className="w-3 h-3" />
                        发布时间
                    </Label>
                    <div className="flex gap-2">
                        <button className={segBtn(timing === "立即发布")} onClick={() => setTiming("立即发布")}>立即发布</button>
                        <button className={segBtn(timing === "定时发布")} onClick={() => setTiming("定时发布")}>定时发布</button>
                    </div>
                    {timing === "定时发布" && (
                        <Input
                            type="datetime-local"
                            value={publishDatetime}
                            onChange={e => setPublishDatetime(e.target.value)}
                            className="bg-card/20 border-border/70 h-9 text-xs"
                        />
                    )}
                </div>
            </div>
        </div>
    )
}

export function KuaishouConfig({ data, onChange }: ConfigProps) {
    const [selectedPOI, setSelectedPOI] = usePlatformField(data, onChange, "kuaishou", "poi", null as any)

    return (
        <div className="space-y-4 p-5 bg-card rounded-2xl border border-border/70 animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-foreground/80">快手配置</h3>
                <Badge variant="outline" className="text-[10px] border-border text-white">快手</Badge>
            </div>

            <div className="grid gap-4">
                {/* 添加地点 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <MapPin className="w-3 h-3" />
                        添加地点
                    </Label>
                    <POIDialog onSelect={setSelectedPOI} />
                    {selectedPOI && (
                        <div className="flex items-center gap-2 p-3 rounded-lg bg-gradient-to-r from-white/10 to-white/10 border border-border">
                            <MapPin className="w-4 h-4 text-white" />
                            <div className="flex-1 min-w-0">
                                <div className="text-xs text-foreground truncate">{selectedPOI.name}</div>
                                <div className="text-[10px] text-muted-foreground truncate">{selectedPOI.address}</div>
                            </div>
                            <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 w-6 p-0 hover:bg-accent/50"
                                onClick={() => setSelectedPOI(null)}
                            >
                                ×
                            </Button>
                        </div>
                    )}
                </div>
            </div>
        </div>
    )
}

export function XhsConfig({ data, onChange }: ConfigProps) {
    const [selectedPOI, setSelectedPOI] = usePlatformField(data, onChange, "xiaohongshu", "poi", null as any)

    return (
        <div className="space-y-4 p-5 bg-card rounded-2xl border border-border/70 animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-foreground/80">小红书配置</h3>
                <Badge variant="outline" className="text-[10px] border-border text-white">小红书</Badge>
            </div>

            <div className="grid gap-4">
                {/* 添加地点 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">添加地点</Label>
                    <POIDialog onSelect={setSelectedPOI} />
                    {selectedPOI && (
                        <div className="flex items-center gap-2 p-2 rounded-lg bg-black border border-primary/30">
                            <MapPin className="w-4 h-4 text-primary" />
                            <span className="text-xs text-foreground truncate">{selectedPOI.name}</span>
                            <Button
                                size="sm"
                                variant="ghost"
                                className="ml-auto h-6 w-6 p-0 hover:bg-accent/50"
                                onClick={() => setSelectedPOI(null)}
                            >
                                ×
                            </Button>
                        </div>
                    )}
                </div>

                {/* 话题标签 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">话题标签</Label>
                    <Input
                        placeholder="输入话题，用空格分隔"
                        className="bg-card/20 border-border/70 text-xs"
                    />
                    <p className="text-[10px] text-foreground/40">例如：#美食 #探店 #生活分享</p>
                </div>
            </div>
        </div>
    )
}

export function BilibiliConfig({ data, onChange }: ConfigProps) {
    const [category, setCategory] = usePlatformField(data, onChange, "bilibili", "category", "生活")
    const [tid, setTid] = usePlatformField(data, onChange, "bilibili", "tid", 160)
    const [copyright, setCopyright] = usePlatformField(data, onChange, "bilibili", "copyright", 1)
    const [source, setSource] = usePlatformField(data, onChange, "bilibili", "source", "")
    const [dynamic, setDynamic] = usePlatformField(data, onChange, "bilibili", "dynamic", "")
    const [cover, setCover] = usePlatformField(data, onChange, "bilibili", "cover", "")
    const [description, setDescription] = usePlatformField(data, onChange, "bilibili", "description", "")
    const [tags, setTags] = usePlatformField(data, onChange, "bilibili", "tags", "")
    const [openSubtitle, setOpenSubtitle] = usePlatformField(data, onChange, "bilibili", "open_subtitle", false)
    // 与 biliup-rs Studio 同名的稿件开关（0/1 或布尔），后端原样随投稿提交
    const [noReprint, setNoReprint] = usePlatformField(data, onChange, "bilibili", "no_reprint", 0)
    const [isOnlySelf] = usePlatformField(data, onChange, "bilibili", "is_only_self", 0)
    const [dolby, setDolby] = usePlatformField(data, onChange, "bilibili", "dolby", 0)
    const [losslessMusic, setLosslessMusic] = usePlatformField(data, onChange, "bilibili", "lossless_music", 0)
    const [upSelectionReply, setUpSelectionReply] = usePlatformField(data, onChange, "bilibili", "up_selection_reply", false)
    const [upCloseReply, setUpCloseReply] = usePlatformField(data, onChange, "bilibili", "up_close_reply", false)
    const [upCloseDanmu, setUpCloseDanmu] = usePlatformField(data, onChange, "bilibili", "up_close_danmu", false)
    const [saveAsDraft, setSaveAsDraft] = useSaveAsDraft(data, onChange, "bilibili")
    const [cover4x3, setCover4x3] = usePlatformField(data, onChange, "bilibili", "cover_4x3", "")
    const [cover16x9, setCover16x9] = usePlatformField(data, onChange, "bilibili", "cover_16x9", "")
    const [matrixSameAsMain, setMatrixSameAsMain] = usePlatformField(data, onChange, "bilibili", "matrix_same_as_main", true)
    const [commercial] = usePlatformField(data, onChange, "bilibili", "commercial", false)
    const [commercialTab, setCommercialTab] = usePlatformField(data, onChange, "bilibili", "commercial_tab", "视频带货")
    const [commercialOption, setCommercialOption] = usePlatformField(data, onChange, "bilibili", "commercial_option", "投稿后再添加商品")
    const [commercialIndustry, setCommercialIndustry] = usePlatformField(data, onChange, "bilibili", "commercial_industry", "")
    const [commercialBrand, setCommercialBrand] = usePlatformField(data, onChange, "bilibili", "commercial_brand", "")
    const [watermark, setWatermark] = usePlatformField(data, onChange, "bilibili", "watermark", false)
    const [hideInSpace, setHideInSpace] = usePlatformField(data, onChange, "bilibili", "hide_in_space", false)

    const setBilibiliVisibility = (privateOnly: boolean) => {
        const settings = data?.platformSettings || {}
        onChange({ platformSettings: {
            ...settings,
            bilibili: { ...(settings.bilibili || {}), is_only_self: privateOnly ? 1 : 0, ...(privateOnly ? { commercial: false } : {}) },
        } })
    }
    const setBilibiliCommercial = (enabled: boolean) => {
        const settings = data?.platformSettings || {}
        onChange({ platformSettings: {
            ...settings,
            bilibili: { ...(settings.bilibili || {}), commercial: enabled, ...(enabled ? { is_only_self: 0 } : {}) },
        } })
    }

    const studioToggles: { label: string; checked: boolean; set: (value: boolean) => void; hidden?: boolean }[] = [
        { label: "禁止转载", checked: noReprint === 1, set: v => setNoReprint(v ? 1 : 0), hidden: copyright !== 1 },
        { label: "添加水印", checked: !!watermark, set: setWatermark },
        { label: "在个人空间-投稿中隐藏", checked: !!hideInSpace, set: setHideInSpace },
        { label: "杜比音效", checked: dolby === 1, set: v => setDolby(v ? 1 : 0) },
        { label: "Hi-Res 无损音质", checked: losslessMusic === 1, set: v => setLosslessMusic(v ? 1 : 0) },
        { label: "精选评论", checked: !!upSelectionReply, set: setUpSelectionReply },
        { label: "关闭评论", checked: !!upCloseReply, set: setUpCloseReply },
        { label: "关闭弹幕", checked: !!upCloseDanmu, set: setUpCloseDanmu },
    ]

    // B站分区（tid）常用列表：与 category 文案联动
    const bilibiliCategories: { label: string; tid: number }[] = [
        { label: "生活", tid: 160 },
        { label: "游戏", tid: 17 },
        { label: "娱乐", tid: 71 },
        { label: "知识", tid: 207 },
        { label: "科技", tid: 188 },
        { label: "音乐", tid: 3 },
        { label: "舞蹈", tid: 129 },
        { label: "影视", tid: 181 },
    ]

    const selectCategory = (label: string) => {
        const found = bilibiliCategories.find(c => c.label === label)
        // 一次 onChange 写 category + tid，避免两次 usePlatformField setter
        // 基于同一份旧 data 先后合并导致后写覆盖前写（分区点了不生效）。
        const settings = data?.platformSettings || {}
        onChange({
            platformSettings: {
                ...settings,
                bilibili: {
                    ...(settings.bilibili || {}),
                    category: label,
                    tid: found ? found.tid : tid,
                },
            },
        })
    }

    return (
        <div className="space-y-4 p-5 bg-card rounded-2xl border border-border/70 animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-foreground/80">B站配置</h3>
                <Badge variant="outline" className="text-[10px] border-border text-white">B站</Badge>
            </div>

            <CreatorPublishModule platform="bilibili" selectedAccountIds={data?.accounts} />

            <div className="space-y-4">
                <SaveAsDraftSwitch checked={!!saveAsDraft} onChange={setSaveAsDraft} hint="点「存草稿」后到B站稿件管理-草稿查看；不会投稿。" />

                <div className="flex items-center justify-between gap-3 rounded-lg border border-border/70 bg-card/20 px-3 py-2">
                    <div>
                        <Label className="text-xs text-muted-foreground">仅自己可见</Label>
                        <p className="text-[10px] text-foreground/40">与商业推广互斥；开启私密会关闭商业推广，开启商业推广会关闭私密。</p>
                    </div>
                    <Switch checked={isOnlySelf === 1} onCheckedChange={setBilibiliVisibility} />
                </div>

                <div className="space-y-2">
                    <CoverPathUpload id="bilibili-cover-4x3" label="首页推荐封面 4:3" value={cover4x3} onChange={setCover4x3} />
                    <CoverPathUpload id="bilibili-cover-16x9" label="个人空间封面 16:9" value={cover16x9} onChange={setCover16x9} />
                    <div className="flex items-center justify-between">
                        <Label className="text-xs text-muted-foreground">封面矩阵第 1 组也用这两张</Label>
                        <Switch checked={!!matrixSameAsMain} onCheckedChange={setMatrixSameAsMain} />
                    </div>
                    <p className="text-[10px] text-foreground/40">两张需同时提供；只在存草稿时生效。账号页面没有封面矩阵时会报错。</p>
                </div>

                <div className="space-y-2 rounded-lg border border-border/70 bg-card/20 px-3 py-2">
                    <div className="flex items-center justify-between">
                        <Label className="text-xs text-muted-foreground">增加商业推广信息</Label>
                        <Switch checked={!!commercial} onCheckedChange={setBilibiliCommercial} />
                    </div>
                    {isOnlySelf === 1 && <p className="text-[10px] text-foreground/40">B站规定仅自己可见的稿件不支持商业推广。</p>}
                    {commercial && (
                        <>
                            <Label className="text-xs text-muted-foreground">推广类型（按账号权限显示）</Label>
                            <div className="flex flex-wrap gap-2">
                                {["视频带货", "花火官方合作", "其他"].map(option => (
                                    <button key={option} type="button" aria-pressed={commercialTab === option} onClick={() => setCommercialTab(option)}
                                        className={cn("cursor-pointer border px-3 py-1 text-xs transition-colors", commercialTab === option ? "border-foreground bg-foreground text-background" : "border-border/70 bg-black text-muted-foreground")}>
                                        {option}
                                    </button>
                                ))}
                            </div>
                            {commercialTab === "视频带货" && (
                                <div className="flex flex-wrap gap-2">
                                    {["投稿后再添加商品", "添加商品投稿"].map(option => (
                                        <button key={option} type="button" aria-pressed={commercialOption === option} onClick={() => setCommercialOption(option)}
                                            className={cn("cursor-pointer border px-3 py-1 text-xs transition-colors", commercialOption === option ? "border-foreground bg-foreground text-background" : "border-border/70 bg-black text-muted-foreground")}>
                                            {option}
                                        </button>
                                    ))}
                                </div>
                            )}
                            {commercialTab === "其他" && (
                                <>
                                    <Input placeholder="行业" value={commercialIndustry} onChange={e => setCommercialIndustry(e.target.value)} className="bg-card/20 border-border/70 text-xs" />
                                    <Input placeholder="推广品牌" value={commercialBrand} onChange={e => setCommercialBrand(e.target.value)} className="bg-card/20 border-border/70 text-xs" />
                                </>
                            )}
                            <p className="text-[10px] text-foreground/40">账号没有所选类型时会报错，不会跳过。B站重新打开草稿时会移除商业推广，投稿前需在页面重新勾选。</p>
                        </>
                    )}
                </div>

                {/* 分区选择（tid） */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">分区</Label>
                    <div className="flex flex-wrap gap-2">
                        {bilibiliCategories.map(option => (
                            <button
                                key={option.label}
                                type="button"
                                aria-pressed={category === option.label}
                                onClick={() => selectCategory(option.label)}
                                className={cn(
                                    "cursor-pointer border px-3 py-1 text-xs transition-colors",
                                    category === option.label
                                        ? "border-foreground bg-foreground text-background"
                                        : "border-border/70 bg-black text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                                )}
                            >
                                {option.label}
                            </button>
                        ))}
                    </div>
                    <Label className="text-xs text-muted-foreground">细分分区 ID</Label>
                    <Input type="number" min={1} value={tid} onChange={e => setTid(Number(e.target.value))} className="bg-card/20 border-border/70 text-xs" />
                    <p className="text-[10px] text-foreground/40">提交使用此分区 ID，可填写对应细分分区。</p>
                </div>

                {/* 版权：自制 / 转载 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">版权</Label>
                    <div className="flex gap-2">
                        {([{ v: 1, label: "自制" }, { v: 2, label: "转载" }]).map(opt => (
                            <button
                                key={opt.v}
                                type="button"
                                aria-pressed={copyright === opt.v}
                                onClick={() => setCopyright(opt.v)}
                                className={cn(
                                    "cursor-pointer border px-3 py-1 text-xs transition-colors",
                                    copyright === opt.v
                                        ? "border-foreground bg-foreground text-background"
                                        : "border-border/70 bg-black text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                                )}
                            >
                                {opt.label}
                            </button>
                        ))}
                    </div>
                </div>

                {/* 转载来源 */}
                {copyright === 2 && (
                    <div className="space-y-2">
                        <Label className="text-xs text-muted-foreground">转载来源</Label>
                        <Input
                            placeholder="填写原作品来源（转载时建议填写）"
                            className="bg-card/20 border-border/70 text-xs"
                            value={source || ""}
                            onChange={(e) => setSource(e.target.value)}
                        />
                    </div>
                )}

                {/* 粉丝动态 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">粉丝动态（可选）</Label>
                    <Input
                        placeholder="发布时同步到粉丝动态的文案"
                        className="bg-card/20 border-border/70 text-xs"
                        value={dynamic || ""}
                        onChange={(e) => setDynamic(e.target.value)}
                    />
                </div>

                {/* 标签 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">B站专属标签（可选）</Label>
                    <Input
                        placeholder="按回车键输入标签"
                        className="bg-card/20 border-border/70 text-xs"
                        value={Array.isArray(tags) ? tags.join(' ') : tags}
                        onChange={(e) => setTags(e.target.value)}
                    />
                    <p className="text-[10px] text-foreground/40">空格或逗号分隔；留空使用素材预设标签。</p>
                </div>
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">B站专属简介（可选）</Label>
                    <textarea value={description} onChange={e => setDescription(e.target.value)} placeholder="留空使用素材简介" className="min-h-24 w-full border border-border/70 bg-card/20 px-3 py-2 text-xs" />
                </div>
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground">B站专属封面（可选）</Label>
                    <Input value={cover} onChange={e => setCover(e.target.value)} placeholder="封面 URL 或本地图片路径；留空使用素材封面" className="bg-card/20 border-border/70 text-xs" />
                </div>
                <div className="flex items-center justify-between">
                    <Label className="text-xs text-muted-foreground">允许观众投稿字幕</Label>
                    <Switch checked={openSubtitle} onCheckedChange={setOpenSubtitle} />
                </div>
                {studioToggles.filter(t => !t.hidden).map(toggle => (
                    <div key={toggle.label} className="flex items-center justify-between">
                        <Label className="text-xs text-muted-foreground">{toggle.label}</Label>
                        <Switch checked={toggle.checked} onCheckedChange={toggle.set} />
                    </div>
                ))}

                {/* 分P提示 */}
                <div className="rounded-xl border border-dashed border-border/70 bg-card/20 px-3 py-2 text-[11px] leading-4 text-muted-foreground">
                    <a href="/publish/bilibili" className="underline">进入B站分P发布</a>，将多个视频按顺序合为一个稿件。矩阵发布的多个素材分别生成独立稿件。
                </div>
            </div>
        </div>
    )
}

export function VideoChannelConfig({ data, onChange }: ConfigProps) {
    // articleUrl：视频号「关联 → 公众号文章 → 粘贴链接」（无确认按钮，见 channels skill）
    const [articleUrl, setArticleUrl] = usePlatformField(data, onChange, "channels", "articleUrl", "" as string)
    const action = data?.platformSettings?.channels?.action || (data?.platformSettings?.channels?.save_as_draft === false ? "publish" : "draft")
    const setAction = (value: string) => {
        const settings = data?.platformSettings || {}
        onChange({ platformSettings: {
            ...settings,
            channels: { ...(settings.channels || {}), action: value, save_as_draft: value === "draft" },
        } })
    }
    const [cover3x4, setCover3x4] = usePlatformField(data, onChange, "channels", "cover_3x4", "")
    const [cover4x3, setCover4x3] = usePlatformField(data, onChange, "channels", "cover_4x3", "")
    const [declareOriginal, setDeclareOriginal] = usePlatformField(data, onChange, "channels", "declare_original", false)
    const videoMark = data?.platformSettings?.channels?.video_mark
        || (data?.platformSettings?.channels?.marketing_mark ? "内容包含营销广告" : "")
    const setVideoMark = (value: string) => {
        const settings = data?.platformSettings || {}
        onChange({
            platformSettings: {
                ...settings,
                channels: {
                    ...(settings.channels || {}),
                    video_mark: value,
                    marketing_mark: value === "内容包含营销广告",
                },
            },
        })
    }
    // miniProgram：挂载小程序（视频号发布页「关联」区；此处采集名称/链接）
    const [miniProgramName, setMiniProgramName] = usePlatformField(data, onChange, "channels", "miniProgramName", "" as string)
    const [selectedLocation, setSelectedLocation] = usePlatformField(data, onChange, "channels", "location", null as any)

    const articleSummary = (() => {
        if (!articleUrl) return null
        const trimmed = articleUrl.replace(/^https?:\/\//, "")
        return trimmed.length > 46 ? trimmed.slice(0, 46) + "…" : trimmed
    })()

    return (
        <div className="space-y-4 p-5 bg-card rounded-2xl border border-border/70 animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-foreground/80">视频号配置</h3>
                <Badge variant="outline" className="text-[10px] border-border text-white">视频号</Badge>
            </div>

            <div className="space-y-2">
                <Label className="text-xs text-muted-foreground">任务动作</Label>
                <div className="grid grid-cols-3 gap-2">
                    {([[
                        "draft", "保存草稿"
                    ], ["preview", "手机预览"], ["publish", "发表"]] as const).map(([value, label]) => (
                        <Button key={value} type="button" variant={action === value ? "default" : "outline"} size="sm" onClick={() => setAction(value)}>{label}</Button>
                    ))}
                </div>
                <p className="text-[10px] text-foreground/40">{action === "draft" ? "保存到视频号草稿箱，不发表。" : action === "preview" ? "请求手机预览，不发表。" : "提交任务后会真实发表。"}</p>
            </div>
            <div className="space-y-2">
                <CoverPathUpload id="channels-cover-3x4" label="个人主页卡片封面 3:4" value={cover3x4} onChange={setCover3x4} />
                <CoverPathUpload id="channels-cover-4x3" label="分享卡片封面 4:3" value={cover4x3} onChange={setCover4x3} />
                <p className="text-[10px] text-foreground/40">只在存草稿时生效。</p>
            </div>
            <div className="space-y-2">
                <Label className="text-xs text-muted-foreground">视频标注</Label>
                <Select value={videoMark || "无需标注"} onValueChange={value => setVideoMark(value === "无需标注" ? "" : value)}>
                    <SelectTrigger className="bg-card/20 border-border/70 text-xs"><SelectValue placeholder="选择视频标注" /></SelectTrigger>
                    <SelectContent>
                        {[
                            "无需标注",
                            "含AI生成内容",
                            "内容为虚构剧情，仅供娱乐",
                            "个人观点，仅供参考",
                            "内容包含营销广告",
                            "内容为自行拍摄",
                            "内容为转载",
                        ].map(mark => <SelectItem key={mark} value={mark}>{mark}</SelectItem>)}
                    </SelectContent>
                </Select>
            </div>
            <div className="flex items-center justify-between gap-3">
                <div>
                    <Label className="text-xs text-muted-foreground">声明原创</Label>
                    <p className="text-[10px] text-foreground/40">开启后在视频号页面勾选原创并确认原创声明条款；未开启则不操作。</p>
                </div>
                <Switch checked={!!declareOriginal} onCheckedChange={setDeclareOriginal} />
            </div>

            <div className="grid gap-4">
                {/* 挂载公众号文章（真实链接粘贴：发布时平台「关联 → 公众号文章」粘贴 URL） */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <FileText className="w-3 h-3" />
                        挂载公众号文章
                    </Label>
                    <Input
                        value={articleUrl || ""}
                        onChange={(e) => setArticleUrl(e.target.value)}
                        placeholder="粘贴公众号文章链接（发布时在「关联 → 公众号文章」填入）"
                        className="bg-card/20 border-border/70 text-xs"
                    />
                    <p className="text-[10px] text-foreground/35">需账号在公众号后台有对应发表记录；发布页选择「关联 → 公众号文章」后自动粘贴此链接。</p>
                    {articleSummary && (
                        <div className="flex items-center gap-2 p-3 rounded-lg bg-gradient-to-r from-white/10 to-white/10 border border-border">
                            <FileText className="w-4 h-4 text-white shrink-0" />
                            <div className="flex-1 min-w-0">
                                <div className="text-[11px] text-muted-foreground truncate">{articleSummary}</div>
                            </div>
                            <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 w-6 p-0 hover:bg-accent/50 shrink-0"
                                onClick={() => setArticleUrl("")}
                            >
                                ×
                            </Button>
                        </div>
                    )}
                </div>

                {/* 挂载小程序（视频号「关联 → 小程序短剧」弹窗按名称搜索点选） */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <Smartphone className="w-3 h-3" />
                        挂载小程序（短剧）
                    </Label>
                    <Input
                        value={miniProgramName || ""}
                        onChange={(e) => setMiniProgramName(e.target.value)}
                        placeholder="小程序/短剧名称，发布时弹窗搜索点选"
                        className="bg-card/20 border-border/70 text-xs"
                    />
                    <p className="text-[10px] text-foreground/35">发布时在「关联 → 小程序短剧」弹窗中按此名称搜索并点选首行；无匹配则点表格首行兜底，失败不阻断发布。</p>
                </div>

                {/* 所在位置 */}
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <MapPin className="w-3 h-3" />
                        所在位置
                    </Label>
                    <POIDialog onSelect={setSelectedLocation} />
                    {selectedLocation && (
                        <div className="flex items-center gap-2 p-3 rounded-lg bg-gradient-to-r from-white/10 to-white/10 border border-border">
                            <MapPin className="w-4 h-4 text-white" />
                            <div className="flex-1 min-w-0">
                                <div className="text-xs text-foreground truncate">{selectedLocation.name}</div>
                                <div className="text-[10px] text-muted-foreground truncate">{selectedLocation.address}</div>
                            </div>
                            <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 w-6 p-0 hover:bg-accent/50"
                                onClick={() => setSelectedLocation(null)}
                            >
                                ×
                            </Button>
                        </div>
                    )}
                </div>
            </div>
        </div>
    )
}

export function TwitterConfig({ data, onChange }: ConfigProps) {
    const title = String((data as any)?.title || "")
    const description = String((data as any)?.description || "")
    const rawTags = (data as any)?.tags || []
    const tags = Array.isArray(rawTags) ? rawTags.map((t: string) => `#${String(t || "").trim().replace(/^#/, "")}`.trim()).filter(Boolean) : []
    const tweet = [title, description].filter(Boolean).join("\n\n") + (tags.length ? "\n\n" + tags.join(" ") : "")
    const count = tweet.length

    return (
        <div className="space-y-4 p-5 bg-card rounded-2xl border border-border/70 animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-foreground/80">推特配置</h3>
                <Badge variant="outline" className="text-[10px] border-border text-white">X / Twitter</Badge>
            </div>

            <div className="grid gap-4">
                <div className="space-y-2">
                    <Label className="text-xs text-muted-foreground flex items-center gap-2">
                        <FileText className="w-3 h-3" />
                        推文正文预览（标题 + 描述 + 话题）
                    </Label>
                    <div className="rounded-lg border border-border/70 bg-black p-3 text-xs leading-5 text-foreground/90 whitespace-pre-wrap break-words min-h-[72px]">
                        {tweet || <span className="text-foreground/30">将在素材元数据的标题 / 描述 / 话题填入后生成</span>}
                    </div>
                    <p className={`text-[10px] ${count > 280 ? "text-red-400" : "text-foreground/40"}`}>
                        {count} / 280 字符{count > 280 ? "（超出会被截断）" : ""}
                    </p>
                </div>

                <div className="rounded-xl border border-dashed border-border/70 bg-card/20 px-3 py-2 text-[11px] leading-4 text-muted-foreground">
                    <p>发布链路：素材媒体（视频/图片）先经 <code className="font-mono">xurl media upload</code> 上传，再用 <code className="font-mono">xurl post</code> 附上媒体发布。</p>
                    <p className="mt-1">账号需在运行后端的主机上用 <code className="font-mono">xurl auth oauth2 --app &lt;app&gt;</code> 完成一次登录（绑定到 <code className="font-mono">~/.xurl</code>）。</p>
                </div>
            </div>
        </div>
    )
}
