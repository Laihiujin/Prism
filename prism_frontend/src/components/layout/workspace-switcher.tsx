"use client"

import * as React from "react"
import { ArrowLeftRight, Check, ChevronDown, Loader2, LogOut, Pencil, Plus, Settings2, Trash2 } from "lucide-react"

import { backendBaseUrl } from "@/lib/env"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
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

export type WorkspaceItem = {
  id: string
  name: string
  description?: string
  builtin?: boolean
  active?: boolean
  in_use?: boolean
  accounts?: number
  materials?: number
  video_files?: number
  data_dir?: string
}

type Props = {
  /** 侧边栏折叠时不渲染 */
  collapsed?: boolean
  className?: string
}

const API = `${backendBaseUrl}/api/v1/workspaces`

async function apiFetch<T>(url: string, init?: RequestInit, retries = 0): Promise<T> {
  let lastError: unknown = null
  for (let attempt = 0; attempt <= retries; attempt += 1) {
    try {
      const response = await fetch(url, {
        cache: "no-store",
        headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
        ...init,
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok || payload?.success === false) {
        throw new Error(payload?.detail || payload?.message || `请求失败 (${response.status})`)
      }
      return payload as T
    } catch (err) {
      lastError = err
      if (attempt < retries) {
        await new Promise((resolve) => setTimeout(resolve, 1500 * (attempt + 1)))
      }
    }
  }
  throw lastError instanceof Error ? lastError : new Error("请求失败")
}

export function WorkspaceSwitcher({ collapsed, className }: Props) {
  const [open, setOpen] = React.useState(false)
  const [items, setItems] = React.useState<WorkspaceItem[]>([])
  const [current, setCurrent] = React.useState<WorkspaceItem | null>(null)
  const [running, setRunning] = React.useState<string>("")
  const [loading, setLoading] = React.useState(false)
  const [busy, setBusy] = React.useState<string>("")
  const [error, setError] = React.useState("")
  const [createOpen, setCreateOpen] = React.useState(false)
  const [newName, setNewName] = React.useState("")
  const [newDesc, setNewDesc] = React.useState("")
  const [renameItem, setRenameItem] = React.useState<WorkspaceItem | null>(null)
  const [renameName, setRenameName] = React.useState("")
  const [renameDesc, setRenameDesc] = React.useState("")
  const [workspaceLoginEnabled, setWorkspaceLoginEnabled] = React.useState(false)
  const [disabledWorkspaces, setDisabledWorkspaces] = React.useState<string[]>([])

  const load = React.useCallback(async (attempt = 0) => {
    setLoading(true)
    setError("")
    try {
      const [data, authRes] = await Promise.all([
        apiFetch<{ workspaces: WorkspaceItem[]; active: string; running: string }>(API, undefined, 2),
        fetch("/api/auth/session", { cache: "no-store" })
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null),
      ])
      const loginOn = Boolean(authRes?.workspaceLoginEnabled)
      const disabled = Array.isArray(authRes?.disabledWorkspaces) ? authRes.disabledWorkspaces : []
      setWorkspaceLoginEnabled(loginOn)
      setDisabledWorkspaces(disabled)
      const disabledSet = new Set(disabled)
      const visibleList = loginOn
        ? (data.workspaces || []).filter((item) => !disabledSet.has(item.id))
        : (data.workspaces || [])
      setItems(visibleList)
      setRunning(data.running || data.active || "")
      setCurrent((data.workspaces || []).find((item) => item.id === data.running) || null)
      setLoading(false)
    } catch (err) {
      // 后端可能正在重启（切换工作区会重启 backend/worker/celery，约 40–60 秒）：自动等待重试
      if (attempt < 30) {
        setTimeout(() => void load(attempt + 1), 4000)
        setError("服务重启中，正在等待恢复…")
        return
      }
      setError(err instanceof Error ? err.message : "读取工作区失败")
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    void load()
  }, [load])

  const activate = async (id: string) => {
    if (workspaceLoginEnabled) {
      setOpen(false)
      window.location.href = `/login?workspace=${encodeURIComponent(id)}`
      return
    }
    setBusy(id)
    setError("")
    try {
      await apiFetch(`${API}/activate`, { method: "POST", body: JSON.stringify({ id }) })
      setRunning(id)
      setItems((prev) => prev.map((item) => ({ ...item, in_use: item.id === id })))
      setOpen(false)
      setError("服务重启中，正在等待恢复…（约 40–60 秒）")
      // 后端会重启（40–60s），恢复后自动刷新整页，让所有列表按新工作区重新加载
      let waited = 0
      const timer = setInterval(async () => {
        waited += 3000
        try {
          const response = await fetch(`${API}/current`, { cache: "no-store" })
          if (response.ok) {
            const payload = await response.json().catch(() => null)
            if (payload?.id === id) {
              clearInterval(timer)
              window.location.reload()
            }
          }
        } catch {
          /* 仍在重启中 */
        }
        if (waited > 180000) clearInterval(timer)
      }, 3000)
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换失败")
    } finally {
      setBusy("")
    }
  }

  const create = async () => {
    if (!newName.trim()) return
    setBusy("__create__")
    setError("")
    try {
      await apiFetch(API, {
        method: "POST",
        body: JSON.stringify({ name: newName.trim(), description: newDesc.trim() }),
      })
      setCreateOpen(false)
      setNewName("")
      setNewDesc("")
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建失败")
    } finally {
      setBusy("")
    }
  }

  const remove = async (id: string) => {
    setBusy(id)
    setError("")
    try {
      await apiFetch(`${API}/${id}`, { method: "DELETE" })
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败")
    } finally {
      setBusy("")
    }
  }

  const openRename = (item: WorkspaceItem) => {
    setRenameItem(item)
    setRenameName(item.name || "")
    setRenameDesc(item.description || "")
    setError("")
  }

  const rename = async () => {
    if (!renameItem || !renameName.trim()) return
    setBusy(renameItem.id)
    setError("")
    try {
      await apiFetch(`${API}/${renameItem.id}`, {
        method: "PATCH",
        body: JSON.stringify({ name: renameName.trim(), description: renameDesc.trim() }),
      })
      setRenameItem(null)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : "重命名失败")
    } finally {
      setBusy("")
    }
  }

  const label = current?.name || (running ? running : "工作区")
  const pendingSwitch = Boolean(running && current && running !== items.find((i) => i.in_use)?.id)

  if (collapsed) {
    return (
      <div className={cn("flex justify-center border-b border-border px-3 py-2", className)}>
        <Settings2 className="h-4 w-4 text-foreground/50" aria-label={`工作区：${label}`} />
      </div>
    )
  }

  return (
    <>
      <div className={cn("relative border-b border-border px-3 py-2", className)}>
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          className="flex h-8 w-full items-center justify-between border border-border bg-background px-2.5 text-left text-[11px] text-foreground/70 transition hover:bg-accent hover:text-foreground"
        >
          <span className="truncate">{label}</span>
          <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 text-foreground/40 transition", open && "rotate-180")} />
        </button>

        {open && (
          <div className="absolute left-3 right-3 top-full z-50 mt-1 border border-border bg-popover p-1 shadow-lg">
            <div className="max-h-64 overflow-y-auto">
              {loading && (
                <div className="flex items-center gap-2 px-2 py-2 text-[11px] text-foreground/50">
                  <Loader2 className="h-3 w-3 animate-spin" /> 读取中…
                </div>
              )}
              {!loading &&
                items.map((item) => {
                  const inUse = item.id === running
                  return (
                    <div
                      key={item.id}
                      className="group flex items-center gap-1 px-2 py-1.5 text-[11px] hover:bg-accent"
                    >
                      <button
                        type="button"
                        onClick={() => !inUse && activate(item.id)}
                        disabled={inUse || busy === item.id}
                        className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                        title={item.data_dir}
                      >
                        {busy === item.id ? (
                          <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
                        ) : inUse ? (
                          <Check className="h-3 w-3 shrink-0 text-emerald-500" />
                        ) : (
                          <span className="h-3 w-3 shrink-0" />
                        )}
                        <span className="truncate">{item.name}</span>
                        <span className="ml-auto shrink-0 text-[10px] text-foreground/35">
                          {item.accounts ?? 0}号 · {item.materials ?? 0}素材
                        </span>
                      </button>
                      {!item.builtin && (
                        <button
                          type="button"
                          onClick={() => openRename(item)}
                          disabled={busy === item.id}
                          className="shrink-0 text-foreground/30 opacity-0 transition hover:text-foreground group-hover:opacity-100 disabled:hidden"
                          title="重命名"
                        >
                          <Pencil className="h-3 w-3" />
                        </button>
                      )}
                      {!item.builtin && (
                        <button
                          type="button"
                          onClick={() => remove(item.id)}
                          disabled={inUse || busy === item.id}
                          className="shrink-0 text-foreground/30 opacity-0 transition hover:text-red-500 group-hover:opacity-100 disabled:hidden"
                          title="删除工作区"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      )}
                    </div>
                  )
                })}
            </div>
            <div className="mt-1 border-t border-border pt-1 space-y-0.5">
              <button
                type="button"
                onClick={() => {
                  setOpen(false)
                  window.location.href = workspaceLoginEnabled ? "/login" : "/login?switch=1"
                }}
                className="flex w-full items-center gap-1.5 px-2 py-1.5 text-[11px] text-foreground/70 hover:bg-accent hover:text-foreground"
              >
                <ArrowLeftRight className="h-3 w-3" /> 切换工作区登录
              </button>
              {workspaceLoginEnabled && (
                <button
                  type="button"
                  onClick={async () => {
                    setOpen(false)
                    await fetch("/auth/logout", { method: "POST" }).catch(() => null)
                    window.location.href = "/login"
                  }}
                  className="flex w-full items-center gap-1.5 px-2 py-1.5 text-[11px] text-foreground/60 hover:bg-accent hover:text-red-400"
                >
                  <LogOut className="h-3 w-3" /> 退出当前工作区
                </button>
              )}
              <button
                type="button"
                onClick={() => setCreateOpen(true)}
                className="flex w-full items-center gap-1.5 px-2 py-1.5 text-[11px] text-foreground/70 hover:bg-accent hover:text-foreground"
              >
                <Plus className="h-3 w-3" /> 新建工作区
              </button>
            </div>
            {error && <p className="px-2 py-1 text-[10px] text-red-500">{error}</p>}
            {pendingSwitch && (
              <p className="px-2 py-1 text-[10px] text-foreground/45">切换后服务会重启，请等 20–40 秒</p>
            )}
          </div>
        )}
      </div>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>新建工作区</DialogTitle>
            <DialogDescription>
              每个工作区有独立的账号、素材、发布记录与浏览器档案，互不影响。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1.5">
              <Label htmlFor="ws-name">名称</Label>
              <Input
                id="ws-name"
                value={newName}
                onChange={(event) => setNewName(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="ws-desc">说明（可选）</Label>
              <Input
                id="ws-desc"
                value={newDesc}
                onChange={(event) => setNewDesc(event.target.value)}
                placeholder="这个工作区用来做什么"
              />
            </div>
            {error && <p className="text-[11px] text-red-500">{error}</p>}
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              取消
            </Button>
            <Button onClick={create} disabled={busy === "__create__" || !newName.trim()}>
              {busy === "__create__" && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              创建
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(renameItem)} onOpenChange={(next) => !next && setRenameItem(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>重命名工作区</DialogTitle>
            <DialogDescription>
              只改显示名与说明，目录不动 —— 账号、素材、发布记录都不受影响。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1.5">
              <Label htmlFor="ws-rename-name">名称</Label>
              <Input
                id="ws-rename-name"
                value={renameName}
                onChange={(event) => setRenameName(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void rename()
                }}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="ws-rename-desc">说明（可选）</Label>
              <Input
                id="ws-rename-desc"
                value={renameDesc}
                onChange={(event) => setRenameDesc(event.target.value)}
              />
            </div>
            {error && <p className="text-[11px] text-red-500">{error}</p>}
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setRenameItem(null)}>
              取消
            </Button>
            <Button onClick={rename} disabled={!renameItem || !renameName.trim() || busy === renameItem?.id}>
              {renameItem && busy === renameItem.id && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
