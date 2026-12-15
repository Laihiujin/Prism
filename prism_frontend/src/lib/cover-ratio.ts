/** 封面比例自动识别：按图片真实像素长宽判定，不依赖平台元数据。 */

export type CoverOrientation = "portrait" | "landscape" | "square"

export interface CoverRatioInfo {
  /** 规范比例标签，如 "3:4"、"16:9" */
  label: string
  /** 比例数值（宽 / 高） */
  value: number
  orientation: CoverOrientation
  /** 是否命中常见比例（16:9 / 9:16 / 4:3 / 3:4 / 1:1 等） */
  standard: boolean
}

const STANDARD_RATIOS: { label: string; ratio: number }[] = [
  { label: "16:9", ratio: 16 / 9 },
  { label: "9:16", ratio: 9 / 16 },
  { label: "4:3", ratio: 4 / 3 },
  { label: "3:4", ratio: 3 / 4 },
  { label: "3:2", ratio: 3 / 2 },
  { label: "2:3", ratio: 2 / 3 },
  { label: "5:4", ratio: 5 / 4 },
  { label: "4:5", ratio: 4 / 5 },
  { label: "1:1", ratio: 1 },
]

const SAFE_INT = (value: unknown): number => {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? Math.round(n) : 0
}

function gcd(a: number, b: number): number {
  let x = Math.abs(a)
  let y = Math.abs(b)
  while (y > 0) {
    const t = y
    y = x % y
    x = t
  }
  return x || 1
}

function orientationOf(value: number): CoverOrientation {
  if (value > 1.02) return "landscape"
  if (value < 0.98) return "portrait"
  return "square"
}

/**
 * 识别封面比例。宽高任意一个缺失或非法时返回 null（此时由调用方显示"未绑定/识别中"）。
 */
export function detectCoverRatio(width?: unknown, height?: unknown): CoverRatioInfo | null {
  const w = SAFE_INT(width)
  const h = SAFE_INT(height)
  if (!w || !h) return null

  const value = w / h
  const orientation = orientationOf(value)
  const standard = STANDARD_RATIOS.find((item) => Math.abs(item.ratio - value) / item.ratio <= 0.01)
  if (standard) {
    return { label: standard.label, value, orientation, standard: true }
  }

  const divisor = gcd(w, h)
  const reducedW = w / divisor
  const reducedH = h / divisor
  const label = reducedW <= 50 && reducedH <= 50
    ? `${reducedW}:${reducedH}`
    : `${value.toFixed(2)}:1`

  return { label, value, orientation, standard: false }
}

export function coverOrientationText(orientation: CoverOrientation): string {
  if (orientation === "landscape") return "横版"
  if (orientation === "portrait") return "竖版"
  return "方形"
}

/** 视频自身的比例，用于给"未绑定封面"的素材提示建议比例。 */
export function detectMaterialRatio(material: {
  aspect_ratio?: string
  video_width?: number
  video_height?: number
  orientation?: string
}): CoverRatioInfo | null {
  const fromPixels = detectCoverRatio(material.video_width, material.video_height)
  if (fromPixels) return fromPixels
  const match = /^\s*(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)\s*$/.exec(material.aspect_ratio || "")
  if (match) {
    const w = Number(match[1])
    const h = Number(match[2])
    if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) {
      return detectCoverRatio(Math.round(w * 100), Math.round(h * 100))
    }
  }
  if (material.orientation === "portrait") return { label: "9:16", value: 9 / 16, orientation: "portrait", standard: true }
  if (material.orientation === "landscape") return { label: "16:9", value: 16 / 9, orientation: "landscape", standard: true }
  return null
}