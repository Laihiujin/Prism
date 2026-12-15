"use client"

import * as React from "react"
import Image from "next/image"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { AnimatePresence, motion } from "framer-motion"
import {
  BarChart3,
  ChevronsLeft,
  ChevronDown,
  ClipboardList,
  Cpu,
  Database,
  QrCode,
  Fingerprint,
  FolderKanban,
  Globe,
  Landmark,
  LayoutDashboard,
  LayoutGrid,
  Newspaper,
  Send,
  Settings,
  ShieldAlert,
  UsersRound,
  Video,
  Boxes,
  Network,
  ImageIcon,
  Layers,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import { HermesLogoIcon } from "@/components/hermes-logo-icon"
import GradientText from "@/components/GradientText"
import { WorkspaceSwitcher } from "@/components/layout/workspace-switcher"
import { isModuleVisible, type ModuleKey } from "@/lib/module-visibility"
import { cn } from "@/lib/utils"

const DouyinIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/douYin.svg" alt="Douyin" width={16} height={16} className="object-contain" />
  </div>
)

const BilibiliIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/bilibili.svg" alt="Bilibili" width={16} height={16} className="object-contain" />
  </div>
)

const KuaishouIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/kuaiShou.svg" alt="Kuaishou" width={16} height={16} className="object-contain" />
  </div>
)

const XhsIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/xiaoHongShu.svg" alt="XHS" width={16} height={16} className="object-contain" />
  </div>
)

const ChannelsIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/shiPingHao.svg" alt="Channels" width={16} height={16} className="object-contain" />
  </div>
)

const TikTokIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/Tiktok.svg" alt="TikTok" width={16} height={16} className="object-contain" />
  </div>
)

const YoutubeIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/youtube.svg" alt="YouTube" width={16} height={16} className="object-contain" />
  </div>
)

const TwitterIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/x.svg" alt="X" width={16} height={16} className="object-contain" />
  </div>
)

const WeiboIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/weibo.svg" alt="Weibo" width={16} height={16} className="object-contain" />
  </div>
)

const WechatMpIcon = ({ className }: { className?: string }) => (
  <div className={cn("relative flex shrink-0 items-center justify-center", className)}>
    <Image src="/wechatMp.svg" alt="WeChat MP" width={16} height={16} className="object-contain" />
  </div>
)

interface NavItem {
  label: string
  href?: string
  icon: React.ElementType
  disabled?: boolean
  external?: boolean
  children?: NavItem[]
  /** 归属的隐藏模块（见 lib/module-visibility）；隐藏时不渲染该入口。 */
  module?: ModuleKey
}

/** 递归丢掉隐藏模块的入口；子项全被隐藏时父项一起不显示。 */
function filterVisible(item: NavItem): NavItem | null {
  if (item.module && !isModuleVisible(item.module)) return null
  if (!item.children?.length) return item
  const children = item.children.map(filterVisible).filter((child): child is NavItem => Boolean(child))
  return children.length ? { ...item, children } : null
}

function matchesNav(item: NavItem, pathname: string): boolean {
  return Boolean(item.href && (pathname === item.href || pathname.startsWith(`${item.href}/`))) || Boolean(item.children?.some(child => matchesNav(child, pathname)))
}

function NestedNavItem({ item, pathname, onNavigate }: { item: NavItem; pathname: string; onNavigate?: () => void }) {
  const Icon = item.icon as React.ComponentType<{ className?: string; suppressHydrationWarning?: boolean }>
  const active = pathname === item.href
  const link = <Link href={item.href || "#"} onClick={onNavigate} className={cn("flex min-w-0 flex-1 items-center gap-2 rounded-xl px-3 py-2 text-sm", active ? "bg-accent text-foreground" : "text-foreground/60 hover:bg-accent hover:text-accent-foreground")}><Icon className="h-4 w-4 shrink-0" /><span className="truncate">{item.label}</span></Link>
  if (!item.children?.length) return link
  const open = false
  return <Collapsible key={`${item.label}-${open}`} defaultOpen={open}>
    <div className="flex items-center">{link}<CollapsibleTrigger asChild><button type="button" aria-label={`展开${item.label}平台`} className="p-2 text-foreground/50"><ChevronDown className="h-4 w-4" /></button></CollapsibleTrigger></div>
    <CollapsibleContent className="space-y-1 border-l border-border/60 ml-4 pl-2">{item.children.map(child => <NestedNavItem key={child.label} item={child} pathname={pathname} onNavigate={onNavigate} />)}</CollapsibleContent>
  </Collapsible>
}

interface NavSection {
  label: string
  items: NavItem[]
}

const navSections: NavSection[] = [
  {
    label: "概览",
    items: [{ label: "仪表盘", href: "/", icon: LayoutDashboard }],
  },
  {
    label: "资源",
    items: [
      { label: "账号管理", href: "/account", icon: UsersRound },
      { label: "素材管理", href: "/materials", icon: FolderKanban, children: [
        { label: "图片素材", href: "/materials/images", icon: ImageIcon },
        { label: "视频素材", href: "/materials/videos", icon: Video, children: [
          { label: "封面素材", href: "/materials/covers", icon: ImageIcon },
        ] },
      ] },
      {
        label: "代理/IP",
        icon: Globe,
        children: [
          { label: "代理管理", href: "/ip-pool", icon: Globe },
          { label: "代理网关", href: "/persona-proxy", icon: Network },
          { label: "Persona", href: "/persona", icon: Fingerprint },
        ],
      },
    ],
  },
  {
    label: "分发",
    items: [
      { label: "矩阵发布", href: "/publish/matrix", icon: LayoutGrid, children: [
        { label: "视频发布", href: "/publish/matrix", icon: Video, children: [
          { label: "抖音", href: "/publish/matrix/douyin", icon: DouyinIcon },
          { label: "快手", href: "/publish/matrix/kuaishou", icon: KuaishouIcon },
          { label: "视频号", href: "/publish/matrix/channels", icon: ChannelsIcon },
          { label: "小红书", href: "/publish/matrix/xiaohongshu", icon: XhsIcon },
          { label: "B站", href: "/publish/matrix/bilibili", icon: BilibiliIcon },
          { label: "TikTok", href: "/publish/matrix/tiktok", icon: TikTokIcon },
          { label: "YouTube", href: "/publish/matrix/youtube", icon: YoutubeIcon },
          { label: "X / 推特", href: "/publish/matrix/twitter", icon: TwitterIcon },
        ] },
        { label: "图片发布", href: "/publish/note", icon: ImageIcon, children: [
          { label: "抖音", href: "/publish/note/douyin", icon: DouyinIcon },
          { label: "快手", href: "/publish/note/kuaishou", icon: KuaishouIcon },
          { label: "小红书", href: "/publish/note/xiaohongshu", icon: XhsIcon },
          { label: "图文预设", href: "/publish/note/presets", icon: Newspaper },
        ] },
        { label: "B站分P", href: "/publish/bilibili", icon: Layers },
      ] },
      { label: "扫码分发", href: "/qr-distribution", icon: QrCode },
      { label: "任务管理", href: "/tasks", icon: ClipboardList },
    ],
  },
  {
    label: "数据",
    items: [
      {
        label: "官方创作者中心数据",
        href: "/official-data",
        icon: Landmark,
        children: [
          { label: "抖音创作者", href: "/official-data/douyin", icon: DouyinIcon },
          { label: "小红书创作者", href: "/official-data/xiaohongshu", icon: XhsIcon },
          { label: "B站创作者", href: "/official-data/bilibili", icon: BilibiliIcon },
          { label: "视频号创作者", href: "/official-data/channels", icon: ChannelsIcon },
          { label: "微博创作者", href: "/official-data/weibo", icon: WeiboIcon },
          { label: "公众号 / 服务号", href: "/official-data/wechat", icon: WechatMpIcon },
          { label: "商业接口", href: "/official-data/commercial", icon: Database },
          { label: "采集中心", href: "/official-data/collector", icon: Cpu },
        ],
      },
      {
        label: "数据中心",
        href: "/analytics",
        icon: BarChart3,
        children: [
          {
            label: "视频数据",
            icon: Video,
            children: [
              { label: "抖音", href: "/analytics/videos/douyin", icon: DouyinIcon },
              { label: "B 站", href: "/analytics/videos/bilibili", icon: BilibiliIcon },
              { label: "快手", href: "/analytics/videos/kuaishou", icon: KuaishouIcon },
              { label: "小红书", href: "/analytics/videos/xiaohongshu", icon: XhsIcon },
              { label: "视频号", href: "/analytics/videos/channels", icon: ChannelsIcon },
              { label: "TikTok", href: "/analytics/videos/tiktok", icon: TikTokIcon },
              { label: "YouTube", href: "/analytics/videos/youtube", icon: YoutubeIcon },
              { label: "微博", href: "/analytics/videos/weibo", icon: WeiboIcon },
            ],
          },
          {
            label: "图文数据",
            icon: Newspaper,
            children: [
              { label: "公众号数据", href: "/analytics/wechat-mp", icon: WechatMpIcon },
            ],
          },
        ],
      },
      { label: "舆情数据", href: "/sentiment", icon: ShieldAlert, module: "sentiment" },
    ],
  },
  {
    label: "智能",
    items: [
      { label: "Hermes Agent", href: "/ai-agent", icon: HermesLogoIcon },
      { label: "飞书协同推送", href: "/feishu-sync", icon: Send },
      { label: "开发者工具", href: "/tools", icon: Boxes },
    ],
  },
  {
    label: "系统",
    items: [
      { label: "系统设置", href: "/settings", icon: Settings },
    ],
  },
]

interface SidebarProps extends React.HTMLAttributes<HTMLDivElement> {
  collapsed: boolean
  setCollapsed: (collapsed: boolean) => void
  showCollapseToggle?: boolean
  onNavigate?: () => void
}

export function SidebarNew({
  className,
  collapsed,
  setCollapsed,
  showCollapseToggle = true,
  onNavigate,
}: SidebarProps) {
  const pathname = usePathname()
  const sections = React.useMemo<NavSection[]>(
    () => navSections
      .map((section) => ({
        ...section,
        items: section.items.map(filterVisible).filter((item): item is NavItem => Boolean(item)),
      }))
      .filter((section) => section.items.length > 0),
    [],
  )

  return (
    <div className="relative flex">
      <motion.aside
        initial={false}
        animate={{ width: collapsed ? 64 : 240 }}
        transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
        className={cn("relative flex h-screen flex-col border-r border-border bg-glass-strong text-foreground", className)}
      >
        <div className="flex h-[52px] items-center justify-between border-b border-border px-4">
          <AnimatePresence mode="wait">
            {!collapsed ? (
              <motion.div
                key="logo-text"
                initial={false}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -20 }}
                transition={{ duration: 0.3 }}
                className="flex items-center gap-3"
              >
                <div className="relative">
                  <img src="/logo.png" alt="Prism Logo" className="h-10 w-10 rounded-full object-cover ring-1 ring-border/80" />
                  <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-background bg-white" />
                </div>
                <GradientText
                  colors={["#FFFFFF", "#C8C8C8", "#FFFFFF"]}
                  animationSpeed={14}
                  className="whitespace-nowrap text-base font-semibold tracking-tight !mx-0 !justify-start"
                >Prism</GradientText>
              </motion.div>
            ) : (
              <motion.div
                key="logo-icon"
                initial={false}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.8 }}
                transition={{ duration: 0.3 }}
              >
                <div className="relative">
                  <img src="/logo.png" alt="Prism Logo" className="h-10 w-10 rounded-full object-cover ring-1 ring-border/80" />
                  <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-background bg-white" />
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <WorkspaceSwitcher collapsed={collapsed} />

        <ScrollArea className="scrollbar-none min-h-0 flex-1 px-2 py-3">
          <nav className="space-y-6">
            {sections.map((section) => (
              <div key={section.label} className="space-y-1">
                <AnimatePresence mode="wait">
                  {!collapsed && (
                    <motion.div
                      key={`section-${section.label}`}
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: "auto" }}
                      exit={{ opacity: 0, height: 0 }}
                      transition={{ duration: 0.2 }}
                    >
                      <h3 className="mb-2 px-3 text-[10px] font-medium uppercase tracking-[0.18em] text-foreground/35">
                        {section.label}
                      </h3>                    </motion.div>
                  )}
                </AnimatePresence>

                <div className="space-y-1">
                  {section.items.map((item) => {
                    const Icon = item.icon as React.ComponentType<{ className?: string; suppressHydrationWarning?: boolean }>
                    const isActive = item.href ? pathname === item.href : false
                    const hasChildren = (item.children?.length ?? 0) > 0

                    if (hasChildren) {
                      const hasActiveChild = matchesNav(item, pathname)
                      const shouldOpen = item.label === "矩阵发布" ? false : hasActiveChild
                      const triggerContent = (
                        <div
                          onClick={collapsed ? () => setCollapsed(false) : undefined}
                          className={cn(
                            "group relative flex w-full cursor-pointer items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-all duration-200",
                            hasActiveChild
                              ? "text-foreground hover:bg-accent hover:text-accent-foreground"
                              : "text-foreground/70 hover:bg-accent hover:text-accent-foreground",
                          )}
                        >
                          <Icon className="relative h-5 w-5 shrink-0" suppressHydrationWarning />
                          <AnimatePresence mode="wait">
                            {!collapsed && (
                              <motion.span
                                key={`text-${item.label}`}
                                initial={false}
                                animate={{ opacity: 1, width: "auto" }}
                                exit={{ opacity: 0, width: 0 }}
                                transition={{ duration: 0.2 }}
                                className="relative overflow-hidden whitespace-nowrap"
                              >
                                {item.label}
                              </motion.span>
                            )}
                          </AnimatePresence>
                          {!collapsed && <ChevronDown className="ml-auto h-4 w-4 text-foreground/40" />}
                        </div>
                      )

                      if (collapsed) {
                        return (
                          <TooltipProvider key={item.label} delayDuration={0}>
                            <Tooltip>
                              <TooltipTrigger asChild>{triggerContent}</TooltipTrigger>
                              <TooltipContent side="right" className="border-border bg-background text-foreground">
                                {item.label}
                              </TooltipContent>
                            </Tooltip>
                          </TooltipProvider>
                        )
                      }

                      return (
                        <Collapsible key={`${item.label}-${shouldOpen}`} defaultOpen={shouldOpen}>
                          {item.href ? <div className="flex items-center"><Link href={item.href} onClick={() => onNavigate?.()} className={cn("flex flex-1 items-center gap-3 rounded-xl px-3 py-2.5 text-sm", isActive ? "bg-accent text-foreground" : "text-foreground/70 hover:bg-accent")}><Icon className="h-5 w-5 shrink-0" /><span>{item.label}</span></Link><CollapsibleTrigger asChild><button type="button" aria-label={`展开${item.label}`} className="p-2 text-foreground/50"><ChevronDown className="h-4 w-4" /></button></CollapsibleTrigger></div> : <CollapsibleTrigger asChild>{triggerContent}</CollapsibleTrigger>}
                          <CollapsibleContent className="space-y-1 pl-4 pt-1">
                            {item.children?.map(child => <NestedNavItem key={child.label} item={child} pathname={pathname} onNavigate={onNavigate} />)}
                          </CollapsibleContent>
                        </Collapsible>
                      )
                    }

                    const itemContent = (
                      <Link
                        href={item.href || "#"}
                        onClick={() => onNavigate?.()}
                        className={cn(
                          "group relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-all duration-200",
                            isActive
                            ? "bg-accent text-foreground"
                            : "text-foreground/70 hover:bg-accent hover:text-accent-foreground",
                        )}
                      >
                        {isActive && (
                          <span className="absolute left-0 top-1/2 h-5 w-[2px] -translate-y-1/2 bg-primary" />
                        )}
                        <Icon
                          className={cn(
                            "relative h-5 w-5 shrink-0 transition-colors",
                            isActive ? "text-primary" : "text-foreground/60 group-hover:text-foreground"
                          )}
                          suppressHydrationWarning
                        />
                        <AnimatePresence mode="wait">
                          {!collapsed && (
                            <motion.span
                              key={`item-${item.label}`}
                              initial={false}
                              animate={{ opacity: 1, width: "auto" }}
                              exit={{ opacity: 0, width: 0 }}
                              transition={{ duration: 0.2 }}
                              className="overflow-hidden whitespace-nowrap"
                            >
                              {item.label}
                            </motion.span>
                          )}
                        </AnimatePresence>
                      </Link>
                    )

                    if (collapsed) {
                      return (
                        <TooltipProvider key={item.label} delayDuration={0}>
                          <Tooltip>
                            <TooltipTrigger asChild>{itemContent}</TooltipTrigger>
                            <TooltipContent side="right" className="border-border bg-background text-foreground">
                              {item.label}
                            </TooltipContent>
                          </Tooltip>
                        </TooltipProvider>
                      )
                    }

                    return <React.Fragment key={item.label}>{itemContent}</React.Fragment>
                  })}
                </div>
              </div>
            ))}
          </nav>
        </ScrollArea>

        {showCollapseToggle && (
          <div className="border-t border-border/80 p-3">
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setCollapsed(!collapsed)}
              className="h-10 w-10 rounded-xl text-foreground/70 hover:bg-accent hover:text-accent-foreground"
            >
              <motion.div animate={{ rotate: collapsed ? 180 : 0 }} transition={{ duration: 0.2 }}>
                <ChevronsLeft className="h-5 w-5" />
              </motion.div>
            </Button>
          </div>
        )}
      </motion.aside>
    </div>
  )
}
