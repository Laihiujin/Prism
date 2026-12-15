import { NextRequest, NextResponse } from "next/server"

import { backendBaseUrl } from "@/lib/env"

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ platform: string }> }
) {
  try {
    const { platform } = await params
    const incoming = await request.json().catch(() => ({}))
    const payload: Record<string, any> = {
      account_ids: incoming?.account_ids,
      // 视频号数据源可切换：creator_center（创作者后台，含播放量）/ tikhub（公开接口）/ auto
      data_source: incoming?.data_source,
    }

    Object.keys(payload).forEach((key) => {
      if (payload[key] === undefined || payload[key] === null) {
        delete payload[key]
      }
    })

    const response = await fetch(
      `${backendBaseUrl}/api/v1/analytics/collect/${encodeURIComponent(platform)}`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
        signal: request.signal,
        cache: "no-store",
      }
    )

    const backend = await response.json().catch(() => null)
    const data = backend?.data ?? backend
    const allFailed = typeof data?.success === "number" && data.success === 0 && Number(data?.failed) > 0
    const success = response.ok && !!backend && backend.success !== false && !allFailed
    const detail = backend?.error || backend?.detail || (!success ? backend?.message : undefined)
    const errors = Array.isArray(data?.errors) ? data.errors : []
    const error = detail || (!success ? errors[0]?.error || (backend ? "采集失败，未确认任何账号数据已更新" : `采集接口返回非 JSON 响应（HTTP ${response.status}）`) : undefined)
    return NextResponse.json(
      { success, data: data ?? {}, message: backend?.message, error, code: backend?.code },
      { status: response.ok ? 200 : response.status }
    )
  } catch (error) {
    console.error("Analytics collect platform error:", error)
    return NextResponse.json({ success: false, error: String(error) }, { status: 500 })
  }
}
