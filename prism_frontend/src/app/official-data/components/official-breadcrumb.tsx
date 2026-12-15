"use client"

import Image from "next/image"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { ChevronRight, Cpu, Database, Landmark, LayoutGrid } from "lucide-react"

import { cn } from "@/lib/utils"
import { CREATOR_PLATFORM_ICONS } from "../types"

export interface BreadcrumbItem {
  label: string
  href?: string
}

const SUBNAV_ITEMS = [
  { key: "overview", label: "中台总览", href: "/official-data", icon: "grid" },
  { key: "douyin", label: "抖音", href: "/official-data/douyin", icon: CREATOR_PLATFORM_ICONS.douyin },
  { key: "xiaohongshu", label: "小红书", href: "/official-data/xiaohongshu", icon: CREATOR_PLATFORM_ICONS.xiaohongshu },
  { key: "bilibili", label: "B站", href: "/official-data/bilibili", icon: CREATOR_PLATFORM_ICONS.bilibili },
  { key: "channels", label: "视频号", href: "/official-data/channels", icon: CREATOR_PLATFORM_ICONS.channels },
  { key: "commercial", label: "商业接口", href: "/official-data/commercial", icon: "commercial" },
  { key: "collector", label: "采集中心", href: "/official-data/collector", icon: "collector" },
]

export function OfficialBreadcrumb({ items }: { items: BreadcrumbItem[] }) {
  const pathname = usePathname()

  return (
    <div className="space-y-2.5">
      {/* Multi-level Breadcrumb */}
      <nav aria-label="面包屑导航" className="flex flex-wrap items-center gap-1.5 font-terminal text-[11px]">
        <Link
          href="/official-data"
          className="inline-flex items-center gap-1 text-muted-foreground transition-colors hover:text-foreground"
        >
          <Landmark className="h-3 w-3" />
          <span>官方数据中台</span>
        </Link>
        {items.map((item, index) => {
          const isLast = index === items.length - 1
          return (
            <span key={`${item.label}-${index}`} className="inline-flex items-center gap-1.5">
              <ChevronRight className="h-3 w-3 text-muted-foreground/50" />
              {item.href && !isLast ? (
                <Link href={item.href} className="text-muted-foreground transition-colors hover:text-foreground">
                  {item.label}
                </Link>
              ) : (
                <span className="max-w-[320px] truncate text-foreground">{item.label}</span>
              )}
            </span>
          )
        })}
      </nav>

      {/* Persistent Multi-level Hub Sub-Navigation */}
      <div className="flex flex-wrap items-center gap-1 border border-border bg-card p-1">
        {SUBNAV_ITEMS.map((nav) => {
          const active =
            nav.href === "/official-data"
              ? pathname === "/official-data"
              : pathname === nav.href || pathname.startsWith(`${nav.href}/`)
          return (
            <Link
              key={nav.key}
              href={nav.href}
              className={cn(
                "inline-flex h-7 items-center gap-1.5 border px-2.5 text-xs transition-colors",
                active
                  ? "border-border bg-primary font-medium text-black hover:bg-primary hover:text-black"
                  : "border-transparent bg-transparent text-foreground/75 hover:border-border hover:bg-accent hover:text-foreground"
              )}
            >
              {nav.icon === "grid" ? (
                <LayoutGrid className="h-3.5 w-3.5" />
              ) : nav.icon === "commercial" ? (
                <Database className="h-3.5 w-3.5" />
              ) : nav.icon === "collector" ? (
                <Cpu className="h-3.5 w-3.5" />
              ) : (
                <Image src={nav.icon} alt={nav.label} width={13} height={13} className="object-contain" />
              )}
              <span>{nav.label}</span>
            </Link>
          )
        })}
      </div>
    </div>
  )
}
