import { NextRequest, NextResponse } from "next/server"
import { isLanHost } from "@/lib/lan-host"

const prefix = "/hermes-dashboard"
const PUBLIC_PREFIXES = ["/login", "/cms", "/auth/", "/api/", "/_next/", "/docs", "/apidocs", "/health"]
const STATIC_EXT = /\.(?:svg|png|jpg|jpeg|gif|webp|ico|css|js|map|woff2?|ttf|eot|json|txt)$/i

async function checkWorkspaceLoginGate(request: NextRequest): Promise<NextResponse | null> {
  const { pathname } = request.nextUrl
  if (
    PUBLIC_PREFIXES.some((p) => pathname === p || pathname.startsWith(p)) ||
    STATIC_EXT.test(pathname)
  ) {
    return null
  }
  const cmsUrl = (process.env.PRISM_CMS_URL || "").trim().replace(/\/+$/, "")
  if (!cmsUrl) return null
  try {
    const res = await fetch(`${cmsUrl}/api/auth/session`, {
      method: "GET",
      headers: { cookie: request.headers.get("cookie") || "" },
      cache: "no-store",
      signal: AbortSignal.timeout(1200),
    })
    if (res.ok) {
      const data = (await res.json()) as { workspaceLoginEnabled?: boolean; authenticated?: boolean }
      if (data?.workspaceLoginEnabled && !data?.authenticated) {
        const loginUrl = new URL("/login", request.url)
        if (pathname && pathname !== "/") loginUrl.searchParams.set("next", pathname)
        return NextResponse.redirect(loginUrl)
      }
    }
  } catch {
    // CMS 未启动或超时时放行本地开发工作台
  }
  return null
}

export async function proxy(request: NextRequest) {
  if (!request.nextUrl.pathname.startsWith(prefix)) {
    const gateResponse = await checkWorkspaceLoginGate(request)
    return gateResponse ?? NextResponse.next()
  }
  const configured = process.env.PRISM_HERMES_PROXY_TARGET
  if (!configured) return new NextResponse(null, { status: 404 })
  let host: URL, target: URL
  try {
    const authority = request.headers.get("host") || ""
    if (!/^[A-Za-z0-9.:[\]-]+$/.test(authority)) return new NextResponse(null, { status: 400 })
    host = new URL("http://" + authority)
    if (!isLanHost(host.hostname)) return new NextResponse(null, { status: 404 })
    target = new URL(configured)
    if (!["http:", "https:"].includes(target.protocol) || target.username || target.password ||
        target.pathname !== "/" || target.search || target.hash) throw new Error("Invalid target")
  } catch {
    return new NextResponse(null, { status: 503 })
  }
  target.pathname = request.nextUrl.pathname.slice(prefix.length) || "/"
  target.search = request.nextUrl.search
  const headers = new Headers(request.headers)
  headers.set("x-forwarded-prefix", prefix)
  headers.set("x-forwarded-host", host.host)
  headers.set("x-forwarded-proto", request.nextUrl.protocol.slice(0, -1))
  headers.delete("forwarded")
  const cookies = (headers.get("cookie") || "").split(";")
    .map((cookie) => cookie.trim()).filter((cookie) => /^(?:__Host-|__Secure-)?hermes_[A-Za-z0-9_-]+=/.test(cookie))
  if (cookies.length) headers.set("cookie", cookies.join("; "))
  else headers.delete("cookie")

  // This bundled Hermes version honors X-Forwarded-Prefix for its router
  // and cookies, but the standalone password page still has two root URLs.
  if (request.method === "GET" && target.pathname === "/login") {
    try {
      const login = await fetch(target, {
        headers: { "x-forwarded-prefix": prefix, "x-forwarded-host": host.host,
          "x-forwarded-proto": request.nextUrl.protocol.slice(0, -1) },
        cache: "no-store", redirect: "manual", signal: AbortSignal.timeout(5000),
      })
      if (!login.ok || !login.headers.get("content-type")?.includes("text/html")) {
        return new NextResponse(null, { status: 502 })
      }
      const html = (await login.text())
        .replace("fetch('/auth/password-login'", "fetch('/hermes-dashboard/auth/password-login'")
        .replace("window.location.assign((data && data.next) || '/');", "window.location.assign('/hermes-dashboard');")
      return new NextResponse(html, { headers: {
        "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN",
      } })
    } catch {
      return new NextResponse(null, { status: 502 })
    }
  }
  return NextResponse.rewrite(target, { request: { headers } })
}

export const config = { matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"] }
