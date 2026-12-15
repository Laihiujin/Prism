import { NextRequest, NextResponse } from "next/server";

import { backendBaseUrl } from "@/lib/env";

export async function DELETE(request: NextRequest) {
  try {
    const incoming = await request.json().catch(() => ({}));
    const response = await fetch(`${backendBaseUrl}/api/v1/analytics/videos`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(incoming ?? {}),
      signal: request.signal,
      cache: "no-store",
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload || payload.success === false) {
      return NextResponse.json({
        success: false,
        error: payload?.error || payload?.detail || payload?.message || `视频数据删除失败（HTTP ${response.status}）`,
      }, { status: response.ok ? 502 : response.status });
    }
    return NextResponse.json({
      success: true,
      message: payload?.message ?? null,
      data: payload?.data ?? null,
    });
  } catch (error) {
    console.error("Analytics videos delete error:", error);
    return NextResponse.json({ success: false, error: String(error) }, { status: 500 });
  }
}

export async function POST(request: NextRequest) {
  try {
    const incoming = await request.json().catch(() => ({}));
    const response = await fetch(`${backendBaseUrl}/api/v1/analytics/videos/recrawl`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(incoming ?? {}),
      signal: request.signal,
      cache: "no-store",
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload || payload.success === false) {
      return NextResponse.json({
        success: false,
        error: payload?.error || payload?.detail || payload?.message || `重抓任务启动失败（HTTP ${response.status}）`,
      }, { status: response.ok ? 502 : response.status });
    }
    return NextResponse.json({ success: true, data: payload?.data ?? null, message: payload?.message ?? null });
  } catch (error) {
    console.error("Analytics videos recrawl start error:", error);
    return NextResponse.json({ success: false, error: String(error) }, { status: 500 });
  }
}

export async function GET(request: NextRequest) {
  try {
    const searchParams = request.nextUrl.searchParams;
    const queryString = searchParams.toString();

    // FastAPI endpoint: /api/v1/analytics/ (returns summary + videos + chartData)
    // 重抓任务状态查询：/api/analytics/videos/recrawl/status → 后端同路径
    const isRecrawlStatus = searchParams.get("recrawl_job_id");
    const jobParam = isRecrawlStatus ? `status/${encodeURIComponent(isRecrawlStatus)}` : "";
    if (isRecrawlStatus) searchParams.delete("recrawl_job_id");
    const url = isRecrawlStatus
      ? `${backendBaseUrl}/api/v1/analytics/videos/recrawl/${jobParam}`
      : queryString
      ? `${backendBaseUrl}/api/v1/analytics/?${queryString}`
      : `${backendBaseUrl}/api/v1/analytics/`;

    const response = await fetch(url, {
      headers: {
        "Content-Type": "application/json",
      },
      cache: "no-store",
      signal: request.signal,
    });

    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload || payload.success === false) {
      return NextResponse.json({
        success: false,
        error: payload?.error || payload?.detail || payload?.message || `视频缓存读取失败（HTTP ${response.status}）`,
      }, { status: response.ok ? 502 : response.status });
    }
    if (isRecrawlStatus) {
      return NextResponse.json({ success: true, data: payload?.data ?? payload ?? null });
    }
    return NextResponse.json({
      success: true,
      data: payload?.videos ?? payload?.data ?? [],
      summary: payload?.summary ?? null,
      chartData: payload?.chartData ?? null,
    });
  } catch (error) {
    console.error("Analytics videos error:", error);
    return NextResponse.json(
      { success: false, error: String(error) },
      { status: 500 }
    );
  }
}
