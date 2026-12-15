import { NextResponse } from "next/server"

import { backendBaseUrl } from "@/lib/env"

export async function GET(request: Request) {
  try {
    const { searchParams } = new URL(request.url)
    const platform = searchParams.get("platform")
    const qs = platform && platform !== "all" ? `?platform=${encodeURIComponent(platform)}` : ""
    const response = await fetch(`${backendBaseUrl}/api/v1/publish/note-presets${qs}`, { cache: "no-store" })
    const payload = await response.json().catch(() => ({}))
    return NextResponse.json(
      {
        code: response.ok ? 200 : response.status,
        msg: response.ok ? null : (payload as any)?.detail || "failed to load note presets",
        data: payload,
      },
      { status: 200 }
    )
  } catch (error) {
    console.error("Failed to load note presets", error)
    return NextResponse.json({ code: 500, msg: "failed to load note presets", data: {} }, { status: 200 })
  }
}

export async function POST(request: Request) {
  try {
    const body = await request.json()
    const response = await fetch(`${backendBaseUrl}/api/v1/publish/note-presets`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    })
    const payload = await response.json().catch(() => ({}))
    return NextResponse.json(
      {
        code: response.ok ? 200 : response.status,
        msg: response.ok ? null : (payload as any)?.detail || "failed to save note preset",
        data: payload,
      },
      { status: 200 }
    )
  } catch (error) {
    console.error("Failed to save note preset", error)
    return NextResponse.json({ code: 500, msg: "failed to save note preset", data: {} }, { status: 200 })
  }
}
