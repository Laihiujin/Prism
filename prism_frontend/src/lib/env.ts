const DEFAULT_BACKEND_URL = `http://127.0.0.1:${7000}`

export function normalizeBackendBaseUrl(raw: string): string {
  const trimmed = (raw || "").trim().replace(/\/+$/, "")
  const normalized = (trimmed || DEFAULT_BACKEND_URL).replace(/\/api\/v1$/i, "")

  try {
    const url = new URL(normalized)
    if (url.hostname === "localhost") {
      url.hostname = "127.0.0.1"
    }
    return url.toString().replace(/\/+$/, "")
  } catch {
    return normalized
  }
}

export const backendBaseUrl = typeof window !== "undefined" ? window.location.origin : normalizeBackendBaseUrl(
  // 服务端（Next.js route handler）优先用容器内可达的后端地址（如 http://app:7000）。
  // 该变量不带 NEXT_PUBLIC_ 前缀，不会被注入浏览器端 bundle，客户端会回落到 NEXT_PUBLIC_BACKEND_URL。
  process.env.PRISM_INTERNAL_BACKEND_URL ??
    process.env.NEXT_PUBLIC_BACKEND_URL ??
    process.env.NEXT_PUBLIC_API_BASE ??
    DEFAULT_BACKEND_URL
)

export const API_ENDPOINTS = {
  base: backendBaseUrl,

  getFiles: `${backendBaseUrl}/api/v1/files`,
  uploadFile: `${backendBaseUrl}/api/v1/files/upload`,
  uploadSave: `${backendBaseUrl}/api/v1/files/upload-save`,
  deleteFile: (fileId: number) => `${backendBaseUrl}/api/v1/files/${fileId}`,
  updateFileMeta: (fileId: number) => `${backendBaseUrl}/api/v1/files/${fileId}`,
  getFile: (fileId: number) => `${backendBaseUrl}/api/v1/files/${fileId}`,
  fileStats: `${backendBaseUrl}/api/v1/files/stats/summary`,

  getValidAccounts: `${backendBaseUrl}/api/v1/accounts`,
  deleteAccount: (accountId: string) => `${backendBaseUrl}/api/v1/accounts/${accountId}`,
  updateUserinfo: (accountId: string) => `${backendBaseUrl}/api/v1/accounts/${accountId}`,
  verifyAccount: (accountId: string) => `${backendBaseUrl}/api/v1/accounts/${accountId}/verify`,
  batchVerify: `${backendBaseUrl}/api/v1/accounts/batch-verify`,
  deepSync: `${backendBaseUrl}/api/v1/accounts/deep-sync`,
  accountStats: `${backendBaseUrl}/api/v1/accounts/stats/summary`,

  postVideo: `${backendBaseUrl}/api/v1/publish`,
  postVideoBatch: `${backendBaseUrl}/api/v1/publish/batch`,

  aiChat: `${backendBaseUrl}/api/v1/ai/chat`,
  aiProviders: `${backendBaseUrl}/api/v1/ai/providers`,
  aiModels: `${backendBaseUrl}/api/v1/ai/models`,
  aiHealth: `${backendBaseUrl}/api/v1/ai/health`,
  aiModelConfigs: `${backendBaseUrl}/api/v1/ai/model-configs`,
  aiTestConnection: `${backendBaseUrl}/api/v1/ai/test-connection`,

  agentContext: `${backendBaseUrl}/api/v1/agent/context`,
  agentSaveScript: `${backendBaseUrl}/api/v1/agent/save-script`,
  agentExecuteScript: `${backendBaseUrl}/api/v1/agent/execute-script`,
  agentScripts: `${backendBaseUrl}/api/v1/agent/scripts`,
  agentExecutions: `${backendBaseUrl}/api/v1/agent/executions`,
  agentScript: (scriptId: string) => `${backendBaseUrl}/api/v1/agent/scripts/${scriptId}`,
  agentOpenClawRun: `${backendBaseUrl}/api/v1/agent/openclaw-run`,
  agentHermesRun: `${backendBaseUrl}/api/v1/agent/hermes-run`,

  AI_PROMPTS: `${backendBaseUrl}/api/v1/ai-prompts`,

  health: `${backendBaseUrl}/health`,
  ping: `${backendBaseUrl}/api/v1/ping`,
}

export const PLATFORM_CODES = {
  XIAOHONGSHU: 1,
  TENCENT: 2,
  DOUYIN: 3,
  KUAISHOU: 4,
  BILIBILI: 5,
  TIKTOK: 6,
  YOUTUBE: 7,
  BAIJIAHAO: 8,
  TWITTER: 9,
  WEIBO: 10,
} as const

export const PLATFORM_NAMES = {
  [PLATFORM_CODES.XIAOHONGSHU]: "小红书",
  [PLATFORM_CODES.TENCENT]: "视频号",
  [PLATFORM_CODES.DOUYIN]: "抖音",
  [PLATFORM_CODES.KUAISHOU]: "快手",
  [PLATFORM_CODES.BILIBILI]: "B 站",
  [PLATFORM_CODES.TIKTOK]: "TikTok",
  [PLATFORM_CODES.YOUTUBE]: "YouTube",
  [PLATFORM_CODES.BAIJIAHAO]: "百家号",
  [PLATFORM_CODES.TWITTER]: "X / Twitter",
  [PLATFORM_CODES.WEIBO]: "微博",
} as const
