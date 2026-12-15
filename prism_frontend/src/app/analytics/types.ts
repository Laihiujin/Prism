export interface VideoAnalytics {
    id: number
    accountId?: string | null
    accountName?: string | null
    accountAvatar?: string | null
    videoId: string
    title: string
    platform: string
    thumbnail?: string | null
    videoUrl?: string | null
    publishDate: string
    duration?: number | null
    playCount: number | null
    likeCount: number | null
    commentCount: number | null
    collectCount: number | null
    shareCount?: number | null
    lastUpdated?: string | null
}

export interface AnalyticsSummary {
    totalVideos: number
    totalPlays: number
    totalLikes: number
    totalComments: number
    totalCollects: number
    avgPlayCount: number
}

export interface RawChartPoint {
    date: string
    playCount: number | null
    likeCount: number | null
    commentCount: number | null
    collectCount: number | null
}

export type ChartMetricKey = "play" | "like" | "comment" | "collect" | "videos"
export type TimeGranularity = "day" | "week" | "month"
export type ChartVisualMode = "area" | "bar"

export interface AggregatedChartBucket {
    bucketKey: string
    label: string
    fullLabel: string
    playCount: number
    likeCount: number
    commentCount: number
    collectCount: number
    shareCount: number
    interactions: number
    videoCount: number
    playsCoveredCount: number
}

export interface PlatformBreakdownItem {
    platform: string
    label: string
    icon: string
    videoCount: number
    videoShare: number
    totalPlays: number
    playsCoveredCount: number
    totalLikes: number
    totalComments: number
    totalCollects: number
    totalShares: number
    totalInteractions: number
    avgInteractions: number
    avgPlays: number | null
}

export interface AccountLeaderboardItem {
    accountId: string
    accountName: string
    accountAvatar?: string | null
    platform: string
    platformLabel: string
    platformIcon: string
    videoCount: number
    totalPlays: number
    playsCoveredCount: number
    totalLikes: number
    totalComments: number
    totalCollects: number
    totalShares: number
    totalInteractions: number
    avgInteractions: number
}
