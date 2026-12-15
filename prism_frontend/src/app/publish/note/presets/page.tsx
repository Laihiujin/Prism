"use client"

import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Pencil, Plus, Trash2 } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { useToast } from "@/components/ui/use-toast"

interface NotePresetRecord {
  preset_id: string
  preset_name: string
  platform: string
  title: string
  note: string
  tags: string[]
  images: string[]
  image_file_ids: number[]
  declaration: string
  settings: Record<string, any>
  created_at?: string
  updated_at?: string
}

const PLATFORMS = [
  { id: "all", label: "全平台通用" },
  { id: "douyin", label: "抖音" },
  { id: "xiaohongshu", label: "小红书" },
  { id: "kuaishou", label: "快手" },
  { id: "bilibili", label: "B站专栏" },
  { id: "wechat_mp", label: "微信公众号" },
]

const PLATFORM_LABELS: Record<string, string> = Object.fromEntries(PLATFORMS.map((p) => [p.id, p.label]))

const EMPTY_FORM = {
  preset_id: "",
  preset_name: "",
  platform: "all",
  title: "",
  note: "",
  tags: "",
  images: "",
  declaration: "",
  author: "",
  digest: "",
  mode: "article",
}

export default function NotePresetsPage() {
  const { toast } = useToast()
  const queryClient = useQueryClient()
  const [filterPlatform, setFilterPlatform] = useState("all")
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState(EMPTY_FORM)

  const { data, isLoading } = useQuery({
    queryKey: ["note-presets", filterPlatform],
    queryFn: async () => {
      const qs = filterPlatform !== "all" ? `?platform=${encodeURIComponent(filterPlatform)}` : ""
      const res = await fetch(`/api/note-presets${qs}`, { cache: "no-store" })
      const json = await res.json()
      return (json?.data?.presets as NotePresetRecord[]) || []
    },
  })

  const saveMutation = useMutation({
    mutationFn: async (payload: any) => {
      const res = await fetch("/api/note-presets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      })
      const json = await res.json()
      if (json?.code !== 200) {
        throw new Error(json?.msg || "保存失败")
      }
      return json
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["note-presets"] })
      toast({ title: editing ? "图文预设已更新" : "图文预设已创建" })
      setDialogOpen(false)
      setForm(EMPTY_FORM)
      setEditing(false)
    },
    onError: (err: any) => {
      toast({ variant: "destructive", title: err?.message || "保存图文预设失败" })
    },
  })

  const deleteMutation = useMutation({
    mutationFn: async (presetId: string) => {
      const res = await fetch(`/api/note-presets/${encodeURIComponent(presetId)}`, { method: "DELETE" })
      const json = await res.json()
      if (json?.code !== 200) {
        throw new Error(json?.msg || "删除失败")
      }
      return json
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["note-presets"] })
      toast({ title: "图文预设已删除" })
    },
    onError: (err: any) => {
      toast({ variant: "destructive", title: err?.message || "删除图文预设失败" })
    },
  })

  const openCreate = () => {
    setEditing(false)
    setForm({
      ...EMPTY_FORM,
      preset_id: `note_${Date.now().toString(36)}`,
      platform: filterPlatform,
    })
    setDialogOpen(true)
  }

  const openEdit = (preset: NotePresetRecord) => {
    setEditing(true)
    setForm({
      preset_id: preset.preset_id,
      preset_name: preset.preset_name,
      platform: preset.platform || "all",
      title: preset.title || "",
      note: preset.note || "",
      tags: (preset.tags || []).join(", "),
      images: (preset.images || []).join("\n"),
      declaration: preset.declaration || "",
      author: String(preset.settings?.author || ""),
      digest: String(preset.settings?.digest || ""),
      mode: String(preset.settings?.mode || "article"),
    })
    setDialogOpen(true)
  }

  const handleSubmit = () => {
    if (!form.preset_id.trim() || !form.preset_name.trim()) {
      toast({ variant: "destructive", title: "请填写预设 ID 和预设名称" })
      return
    }
    const settings: Record<string, any> = {}
    if (form.platform === "wechat_mp") {
      if (form.author.trim()) settings.author = form.author.trim()
      if (form.digest.trim()) settings.digest = form.digest.trim()
      settings.mode = form.mode || "article"
    }
    saveMutation.mutate({
      preset_id: form.preset_id.trim(),
      preset_name: form.preset_name.trim(),
      platform: form.platform,
      title: form.title,
      note: form.note,
      tags: form.tags
        .split(/[,，\s]+/)
        .map((t) => t.trim().replace(/^#/, ""))
        .filter(Boolean),
      images: form.images
        .split(/\r?\n/)
        .map((p) => p.trim())
        .filter(Boolean),
      declaration: form.declaration.trim(),
      settings,
    })
  }

  const presets = data || []

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">图文发布预设</h1>
          <p className="text-sm text-muted-foreground mt-1">
            管理跨平台图文模板（支持抖音、小红书、快手、B站专栏、微信公众号），仅保存模板不触发发布。
          </p>
        </div>
        <Button onClick={openCreate} className="border border-border">
          <Plus className="w-4 h-4 mr-2" />
          新建图文预设
        </Button>
      </div>

      <div className="flex flex-wrap gap-2">
        {PLATFORMS.map((plat) => (
          <Button
            key={plat.id}
            size="sm"
            variant={filterPlatform === plat.id ? "default" : "outline"}
            className="border-border"
            onClick={() => setFilterPlatform(plat.id)}
          >
            {plat.label}
          </Button>
        ))}
      </div>

      {isLoading ? (
        <div className="text-sm text-muted-foreground py-8">正在加载图文预设...</div>
      ) : presets.length === 0 ? (
        <Card className="border-border">
          <CardContent className="py-12 text-center text-sm text-muted-foreground">
            暂无图文预设。点击右上角「新建图文预设」创建第一条模板。
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {presets.map((preset) => (
            <Card key={preset.preset_id} className="border-border flex flex-col justify-between">
              <CardHeader className="pb-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <CardTitle className="text-base truncate">{preset.preset_name}</CardTitle>
                    <CardDescription className="text-xs mt-1 font-mono truncate">
                      ID: {preset.preset_id}
                    </CardDescription>
                  </div>
                  <Badge variant="outline" className="border-border shrink-0">
                    {PLATFORM_LABELS[preset.platform] || preset.platform}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                {preset.title && (
                  <div>
                    <span className="text-xs text-muted-foreground">标题：</span>
                    <span className="line-clamp-1">{preset.title}</span>
                  </div>
                )}
                {preset.note && (
                  <p className="text-xs text-muted-foreground line-clamp-3 whitespace-pre-wrap">{preset.note}</p>
                )}
                <div className="flex flex-wrap gap-1.5">
                  {(preset.tags || []).map((tag) => (
                    <Badge key={tag} variant="secondary" className="text-xs">
                      #{tag}
                    </Badge>
                  ))}
                  {preset.declaration && (
                    <Badge variant="outline" className="border-border text-xs">
                      声明: {preset.declaration}
                    </Badge>
                  )}
                  {(preset.images || []).length > 0 && (
                    <Badge variant="outline" className="border-border text-xs">
                      {preset.images.length} 张图
                    </Badge>
                  )}
                </div>
                <div className="flex items-center justify-between pt-2 border-t border-border">
                  <span className="text-xs text-muted-foreground">
                    {preset.updated_at ? `更新于 ${preset.updated_at}` : ""}
                  </span>
                  <div className="flex items-center gap-1">
                    <Button variant="ghost" size="sm" onClick={() => openEdit(preset)}>
                      <Pencil className="w-3.5 h-3.5 mr-1" />
                      编辑
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-destructive hover:text-destructive"
                      onClick={() => deleteMutation.mutate(preset.preset_id)}
                    >
                      <Trash2 className="w-3.5 h-3.5 mr-1" />
                      删除
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-xl border-border">
          <DialogHeader>
            <DialogTitle>{editing ? "编辑图文预设" : "新建图文预设"}</DialogTitle>
            <DialogDescription>保存后可配合各平台预览（preview_note_*）与存草稿（save_draft_note_to_*）复用。</DialogDescription>
          </DialogHeader>
          <div className="space-y-3 max-h-[65vh] overflow-y-auto pr-1">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label>预设 ID</Label>
                <Input
                  value={form.preset_id}
                  disabled={editing}
                  onChange={(e) => setForm((f) => ({ ...f, preset_id: e.target.value }))}
                  placeholder="例如 wechat_launch_01"
                  className="border-border"
                />
              </div>
              <div className="space-y-1">
                <Label>预设名称</Label>
                <Input
                  value={form.preset_name}
                  onChange={(e) => setForm((f) => ({ ...f, preset_name: e.target.value }))}
                  placeholder="例如 公众号新品图文模板"
                  className="border-border"
                />
              </div>
            </div>

            <div className="space-y-1">
              <Label>适用平台</Label>
              <div className="flex flex-wrap gap-2">
                {PLATFORMS.map((plat) => (
                  <Button
                    key={plat.id}
                    type="button"
                    size="sm"
                    variant={form.platform === plat.id ? "default" : "outline"}
                    className="border-border"
                    onClick={() => setForm((f) => ({ ...f, platform: plat.id }))}
                  >
                    {plat.label}
                  </Button>
                ))}
              </div>
            </div>

            <div className="space-y-1">
              <Label>标题</Label>
              <Input
                value={form.title}
                onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))}
                placeholder="图文标题"
                className="border-border"
              />
            </div>

            <div className="space-y-1">
              <Label>正文</Label>
              <Textarea
                rows={4}
                value={form.note}
                onChange={(e) => setForm((f) => ({ ...f, note: e.target.value }))}
                placeholder="图文正文内容"
                className="border-border"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label>话题标签（逗号分隔）</Label>
                <Input
                  value={form.tags}
                  onChange={(e) => setForm((f) => ({ ...f, tags: e.target.value }))}
                  placeholder="智能家居, 新品测评"
                  className="border-border"
                />
              </div>
              <div className="space-y-1">
                <Label>自主声明（可选）</Label>
                <Input
                  value={form.declaration}
                  onChange={(e) => setForm((f) => ({ ...f, declaration: e.target.value }))}
                  placeholder="例如 AI生成"
                  className="border-border"
                />
              </div>
            </div>

            <div className="space-y-1">
              <Label>有序图片路径（每行一张，可选）</Label>
              <Textarea
                rows={2}
                value={form.images}
                onChange={(e) => setForm((f) => ({ ...f, images: e.target.value }))}
                placeholder="/app/data/images/01.jpg"
                className="border-border font-mono text-xs"
              />
            </div>

            {form.platform === "wechat_mp" && (
              <div className="grid grid-cols-2 gap-3 pt-2 border-t border-border">
                <div className="space-y-1">
                  <Label>公众号作者（可选）</Label>
                  <Input
                    value={form.author}
                    onChange={(e) => setForm((f) => ({ ...f, author: e.target.value }))}
                    placeholder="作者名（最多 16 字）"
                    className="border-border"
                  />
                </div>
                <div className="space-y-1">
                  <Label>公众号图文模式</Label>
                  <div className="flex gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant={form.mode === "article" ? "default" : "outline"}
                      className="border-border"
                      onClick={() => setForm((f) => ({ ...f, mode: "article" }))}
                    >
                      图文文章
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={form.mode === "image_text" ? "default" : "outline"}
                      className="border-border"
                      onClick={() => setForm((f) => ({ ...f, mode: "image_text" }))}
                    >
                      图片消息/小绿书
                    </Button>
                  </div>
                </div>
                <div className="col-span-2 space-y-1">
                  <Label>公众号摘要（可选）</Label>
                  <Input
                    value={form.digest}
                    onChange={(e) => setForm((f) => ({ ...f, digest: e.target.value }))}
                    placeholder="摘要（最多 120 字）"
                    className="border-border"
                  />
                </div>
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" className="border-border" onClick={() => setDialogOpen(false)}>
              取消
            </Button>
            <Button onClick={handleSubmit} disabled={saveMutation.isPending}>
              {saveMutation.isPending ? "保存中..." : "保存预设"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
