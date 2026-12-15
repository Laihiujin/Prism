import { NextRequest, NextResponse } from "next/server";

import { backendBaseUrl } from "@/lib/env";

export async function GET(request: NextRequest) {
  try {
    const incomingParams = new URLSearchParams(request.nextUrl.searchParams);
    const includeRaw = incomingParams.get("includeRaw") === "true";
    incomingParams.delete("includeRaw");

    const queryString = incomingParams.toString();
    const url = queryString
      ? `${backendBaseUrl}/api/v1/analytics/?${queryString}`
      : `${backendBaseUrl}/api/v1/analytics/`;

    const response = await fetch(url, {
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
      },
    });

    const payload = await response.json().catch(() => ({}));

    if (!includeRaw && payload && Array.isArray(payload.videos)) {
      payload.videos = payload.videos.map((video: Record<string, unknown>) => {
        if (!video || typeof video !== "object" || !("rawData" in video)) {
          return video;
        }
        const rest = { ...video };
        delete rest.rawData;
        return rest;
      });
    }

    return NextResponse.json(payload, { status: response.status });
  } catch (error) {
    console.error("Analytics route error:", error);
    return NextResponse.json(
      { success: false, error: String(error) },
      { status: 500 }
    );
  }
}
