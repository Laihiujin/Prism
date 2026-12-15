import { backendBaseUrl } from "@/lib/env"
import { toFileUrl } from "@/lib/file-url"

/**
 * 视频首帧按需提取：同一素材只请求一次，限制并发，避免一次打开列表触发大量 ffmpeg。
 * 结果（含失败）缓存在模块级 Map，页面切换后复用。
 */
const firstFrameCache = new Map<string, string | null>()
const firstFramePending = new Map<string, Promise<string | null>>()
const MAX_CONCURRENT = 2
let activeRequests = 0
const waiters: Array<() => void> = []

function acquireSlot(): Promise<void> {
  if (activeRequests < MAX_CONCURRENT) {
    activeRequests += 1
    return Promise.resolve()
  }
  return new Promise((resolve) => {
    waiters.push(() => {
      activeRequests += 1
      resolve()
    })
  })
}

function releaseSlot(): void {
  activeRequests = Math.max(0, activeRequests - 1)
  const next = waiters.shift()
  if (next) next()
}

/** 返回视频首帧图片 URL；提取失败返回 null（也会缓存，避免重复请求）。 */
export function ensureVideoFirstFrame(fileId: string): Promise<string | null> {
  const cached = firstFrameCache.get(fileId)
  if (cached !== undefined) return Promise.resolve(cached)
  const pending = firstFramePending.get(fileId)
  if (pending) return pending

  const task = (async () => {
    await acquireSlot()
    try {
      const response = await fetch(`${backendBaseUrl}/api/v1/files/${encodeURIComponent(fileId)}/first-frame`)
      const payload = await response.json().catch(() => ({}))
      const path = payload?.data?.first_frame_path as string | undefined
      if (!response.ok || !path) throw new Error(payload?.detail || "首帧提取失败")
      const url = toFileUrl(path)
      firstFrameCache.set(fileId, url)
      return url
    } catch {
      firstFrameCache.set(fileId, null)
      return null
    } finally {
      firstFramePending.delete(fileId)
      releaseSlot()
    }
  })()

  firstFramePending.set(fileId, task)
  return task
}