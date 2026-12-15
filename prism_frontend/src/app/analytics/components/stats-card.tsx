"use client"

import type { ReactNode } from "react"
import { cn } from "@/lib/utils"

interface StatsCardProps {
  title: string
  value: string
  sublabel?: string
  meta?: string
  icon: ReactNode
  onClick?: () => void
  isActive?: boolean
}

export function StatsCard({
  title,
  value,
  sublabel,
  meta,
  icon,
  onClick,
  isActive,
}: StatsCardProps) {
  const interactive = Boolean(onClick)
  return (
    <div
      role={interactive ? "button" : undefined}
      tabIndex={interactive ? 0 : undefined}
      onClick={onClick}
      onKeyDown={
        interactive
          ? (event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault()
                onClick?.()
              }
            }
          : undefined
      }
      className={cn(
        "group relative flex flex-col justify-between bg-card px-4 py-3.5 text-left transition-colors",
        interactive && "cursor-pointer hover:bg-accent/55 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        isActive && "bg-accent/70"
      )}
    >
      {/* Active monochrome top accent bar */}
      <span
        aria-hidden="true"
        className={cn(
          "pointer-events-none absolute inset-x-0 top-0 h-[2px] transition-opacity",
          isActive ? "bg-foreground opacity-100" : "bg-foreground/30 opacity-0 group-hover:opacity-60"
        )}
      />

      <div className="flex items-center justify-between gap-2">
        <span
          className={cn(
            "font-terminal text-[10px] font-medium uppercase tracking-[0.12em] transition-colors",
            isActive ? "text-foreground" : "text-muted-foreground group-hover:text-foreground/80"
          )}
        >
          {title}
        </span>
        <span
          className={cn(
            "flex h-6 w-6 shrink-0 items-center justify-center border border-border bg-black transition-colors",
            isActive ? "text-foreground" : "text-foreground/60 group-hover:text-foreground"
          )}
        >
          {icon}
        </span>
      </div>

      <div className="mt-2 font-terminal text-xl font-semibold tracking-tight tabular-nums text-foreground xl:text-2xl">
        {value}
      </div>

      <div className="mt-1.5 space-y-0.5">
        {meta && (
          <p className="truncate font-terminal text-[11px] font-medium tabular-nums text-foreground/80">
            {meta}
          </p>
        )}
        {sublabel && (
          <p className="truncate text-[10px] tabular-nums text-muted-foreground">
            {sublabel}
          </p>
        )}
      </div>
    </div>
  )
}
