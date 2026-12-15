import { backendBaseUrl } from "@/lib/env"

/**
 * 把素材/封面字段统一成浏览器可访问的 URL。
 * 后端返回的可能是绝对 URL、`/getFile?...`、或相对文件名（如 `covers/xxx.png`）。
 */
export function toFileUrl(raw?: string | null): string {
  if (!raw) return ""
  const value = String(raw).trim()
  if (!value) return ""
  if (/^(https?:|data:|blob:)/i.test(value)) return value
  if (value.startsWith("/getFile")) return `${backendBaseUrl}${value}`
  return `${backendBaseUrl}/getFile?filename=${encodeURIComponent(value)}`
}