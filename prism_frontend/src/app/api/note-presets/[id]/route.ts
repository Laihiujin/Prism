import { NextResponse } from "next/server"

import { backendBaseUrl } from "@/lib/env"

export async function DELETE(_request: Request, context: { params: Promise<{ id: string }> }) {
  try {
    const { id } = await context.params
    const response = await fetch(
      `${backendBaseUrl}/api/v1/publish/note-presets/${encodeURIComponent(id)}`,
      { method: "DELETE", cache: "no-store" }
    )
    const payload = await response.json().catch(() => ({}))
    return NextResponse.json(
      {
        code: response.ok ? 200 : response.status,
        msg: response.ok ? null : (payload as any)?.detail || "failed to delete note preset",
        data: payload,
      },
      { status: 200 }
    )
  } catch (error) {
    console.error("Failed to delete note preset", error)
    return NextResponse.json({ code: 500, msg: "failed to delete note preset", data: {} }, { status: 200 })
  }
}
