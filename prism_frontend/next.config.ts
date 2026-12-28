import type { NextConfig } from "next"
import { readFileSync } from "node:fs"
import path from "node:path"

// prepare/discover publishes the unique live API. Do not keep an inherited,
// stale loopback port in rewrites or server route handlers after a restart.
function runtimeBackendUrl(): string | undefined {
  const configured = [process.env.PRISM_INTERNAL_BACKEND_URL, process.env.PRISM_BACKEND_URL,
    process.env.NEXT_PUBLIC_BACKEND_URL, process.env.NEXT_PUBLIC_API_BASE]
    .filter((value): value is string => Boolean(value))
  for (const explicit of configured) {
    try {
      const url = new URL(explicit)
      // 容器化部署（backend 是 compose 服务名）时显式地址不是回环主机，
      // 原先直接 return undefined 会丢掉它并回落到 127.0.0.1:7000，导致 500。
      if (!["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)) return normalizeBackendUrl(explicit)
    } catch { return }
  }
  const configuredPort = Number(process.env.PRISM_BACKEND_PORT || process.env.BACKEND_PORT || 7000)
  if (!Number.isInteger(configuredPort) || configuredPort < 1 || configuredPort > 65535) {
    throw new Error("Invalid configured Prism backend port")
  }
  const canonical = `http://127.0.0.1:${configuredPort}`
  try {
    const data = process.env.PRISM_RUNTIME_DATA_DIR || path.join(__dirname, "..", "runtime-data")
    const state = JSON.parse(readFileSync(path.join(data, "runtime.json"), "utf8"))
    const url = new URL(state.backend_url)
    if (url.protocol !== "http:" || !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) ||
        Number(url.port) !== state.backend_port || state.backend_port !== configuredPort) return canonical
    return url.origin
  } catch { return canonical }
}

const discoveredBackendUrl = runtimeBackendUrl()

function normalizeBackendUrl(raw: string): string {
  const fallback = `http://127.0.0.1:${7000}`
  const trimmed = (raw || "").trim().replace(/\/+$/, "")
  const candidate = trimmed || fallback

  try {
    const url = new URL(candidate)
    if (url.hostname === "localhost") {
      url.hostname = "127.0.0.1"
    }
    return url.toString().replace(/\/+$/, "")
  } catch {
    return fallback
  }
}

const publicBackendUrl = normalizeBackendUrl(
  discoveredBackendUrl || process.env.NEXT_PUBLIC_BACKEND_URL || process.env.NEXT_PUBLIC_API_BASE || `http://127.0.0.1:${7000}`
)

const internalBackendUrl = normalizeBackendUrl(
  discoveredBackendUrl || process.env.PRISM_INTERNAL_BACKEND_URL ||
    process.env.PRISM_BACKEND_URL ||
    process.env.NEXT_PUBLIC_PRISM_BACKEND_URL ||
    publicBackendUrl
)

if (discoveredBackendUrl) process.env.PRISM_INTERNAL_BACKEND_URL = internalBackendUrl

function toRemotePattern(
  rawUrl: string
): { protocol: "http" | "https"; hostname: string; port?: string; pathname?: string } {
  const url = new URL(rawUrl)
  return {
    protocol: url.protocol.replace(":", "") as "http" | "https",
    hostname: url.hostname,
    ...(url.port ? { port: url.port } : {}),
  }
}

const backendPatterns = [publicBackendUrl, internalBackendUrl].map(toRemotePattern)

const localhostPatterns: Array<{ protocol: "http" | "https"; hostname: string; port?: string }> = [
  { protocol: "http", hostname: "localhost" },
  { protocol: "http", hostname: "127.0.0.1" },
  { protocol: "https", hostname: "localhost" },
  { protocol: "https", hostname: "127.0.0.1" },
]

const nextConfig: NextConfig = {
  // `output: "standalone"` is required by the desktop packaging pipeline
  // (desktop-electron copies `.next/standalone`), but Next 16.3 breaks on
  // Vercel when an adapter is injected (NEXT_ADAPTER_PATH) while standalone
  // output is enabled: the adapter build no longer emits
  // `.next/next-server.js.nft.json`, yet `copyTracedFiles` still reads it
  // unconditionally -> ENOENT in "Running onBuildComplete from Vercel".
  // See vercel/next.js#96646 (fixed upstream in canary only, #97287).
  // Vercel sets `VERCEL=1`; drop standalone there and keep it elsewhere.
  output: process.env.VERCEL ? undefined : "standalone",
  experimental: {
    // 浏览器冷启动生成二维码/短信登录在云端低配容器可能超过 Next 默认 30s 反代超时；
    // 与 automation_worker/client.py (120s) 和 cms-public-nginx.conf (120s) 对齐。
    proxyTimeout: 120_000,
  },
  typescript: {
    // Skip type-checking during desktop packaging builds.
    ignoreBuildErrors: true,
  },
  turbopack: {
    root: __dirname,
  },
  webpack(config, { dev }) {
    if (
      !dev &&
      process.env.PRISM_DISABLE_CSS_MINIFY === "1" &&
      Array.isArray(config.optimization?.minimizer)
    ) {
      config.optimization.minimize = false
      config.optimization.minimizer = config.optimization.minimizer.filter((minimizer: unknown) => {
        const name = (minimizer as { constructor?: { name?: string } })?.constructor?.name
        return name !== "CssMinimizerPlugin"
      })
    }
    return config
  },
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "api.dicebear.com",
      },
      {
        protocol: "https",
        hostname: "api.qrserver.com",
      },
      {
        protocol: "https",
        hostname: "images.unsplash.com",
      },
      {
        protocol: "https",
        hostname: "wx.qlogo.cn",
      },
      {
        protocol: "https",
        hostname: "res.wx.qq.com",
      },
      {
        protocol: "https",
        hostname: "p3-pc.douyinpic.com",
      },
      {
        protocol: "https",
        hostname: "p9-pc.douyinpic.com",
      },
      {
        protocol: "https",
        hostname: "p11.douyinpic.com",
      },
      {
        protocol: "https",
        hostname: "**.yximgs.com",
      },
      {
        protocol: "https",
        hostname: "**.xhscdn.com",
      },
      {
        protocol: "https",
        hostname: "i0.hdslb.com",
      },
      {
        protocol: "https",
        hostname: "i1.hdslb.com",
      },
      {
        protocol: "https",
        hostname: "i2.hdslb.com",
      },
      ...localhostPatterns,
      ...backendPatterns,
    ],
  },

  async rewrites() {
    const docsRewrites = [
      {
        source: "/docs",
        destination: `${internalBackendUrl}/apidocs/`,
      },
      {
        source: "/apidocs/:path*",
        destination: `${internalBackendUrl}/apidocs/:path*`,
      },
      {
        source: "/flasgger_static/:path*",
        destination: `${internalBackendUrl}/flasgger_static/:path*`,
      },
    ]

    const backendRewrites = [
      {
        source: "/api/chat",
        destination: `${internalBackendUrl}/api/v1/ai/chat`,
      },
      {
        source: "/api/v1/:path*",
        destination: `${internalBackendUrl}/api/v1/:path*`,
      },
      {
        source: "/openapi/:path*",
        destination: `${internalBackendUrl}/openapi/:path*`,
      },
      {
        source: "/api/:path*",
        destination: `${internalBackendUrl}/api/v1/:path*`,
      },
      {
        source: "/getFile",
        destination: `${internalBackendUrl}/getFile`,
      },
      {
        source: "/getFiles",
        destination: `${internalBackendUrl}/getFiles`,
      },
      {
        source: "/getValidAccounts",
        destination: `${internalBackendUrl}/getValidAccounts`,
      },
      {
        source: "/uploadSave",
        destination: `${internalBackendUrl}/uploadSave`,
      },
      {
        source: "/deleteFile",
        destination: `${internalBackendUrl}/deleteFile`,
      },
      {
        source: "/updateFileMeta",
        destination: `${internalBackendUrl}/updateFileMeta`,
      },
      {
        source: "/health",
        destination: `${internalBackendUrl}/health`,
      },
    ]

    // CMS 是独立带密码的后台网关（cms-gateway.cjs），由 /cms 页面承载。
    // 通过 Next 同源反代到 cms 容器，这样 /cms、登录 Cookie、/api/cms/* 都留在
    // 3000 端口下，不需要再对外暴露 8441。容器内 PRISM_CMS_URL 指向 cms 服务。
    const cmsUrl = (process.env.PRISM_CMS_URL || "").trim().replace(/\/+$/, "")
    const cmsRewrites = cmsUrl ? [
      { source: "/cms", destination: `${cmsUrl}/cms` },
      { source: "/api/cms/:path*", destination: `${cmsUrl}/api/cms/:path*` },
      { source: "/api/auth/:path*", destination: `${cmsUrl}/api/auth/:path*` },
      // CMS 的登录页与会话端点：未登录访问 /cms 时它 303 到 /login，
      // 所以 /login 也必须代理过来，否则跟着跳转就变 404。
      { source: "/login", destination: `${cmsUrl}/login` },
      { source: "/auth/login", destination: `${cmsUrl}/auth/login` },
      { source: "/auth/setup", destination: `${cmsUrl}/auth/setup` },
      { source: "/auth/password", destination: `${cmsUrl}/auth/password` },
      { source: "/auth/logout", destination: `${cmsUrl}/auth/logout` },
    ] : []

    return {
      beforeFiles: [...docsRewrites, ...cmsRewrites],
      afterFiles: [],
      fallback: backendRewrites,
    }
  },
}

export default nextConfig
