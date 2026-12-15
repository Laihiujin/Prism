"use client"

import { useEffect, useMemo, useState } from "react"
import Image from "next/image"
import { Eye, Film, ImageIcon, Loader2 } from "lucide-react"

import { toFileUrl } from "@/lib/file-url"
import { ensureVideoFirstFrame } from "@/lib/video-thumbnail"
import { type Material } from "@/lib/mock-data"
import { cn } from "@/lib/utils"

interface MaterialThumbnailProps {
  material: Material
  onPreview?: (material: Material) => void
  /** 缩略图尺寸，默认 44px 方形 */
  size?: number
  className?: string
}

/**
 * 素材缩略图：图片用自身画面，视频自动提取首帧；点击打开预览。
 */
export function MaterialThumbnail({ material, onPreview, size = 44, className }: MaterialThumbnailProps) {
  const isImage = material.type === "image"
  const isVideo = material.type === "video"

  const imageSrc = useMemo(
    () => (isImage ? toFileUrl(material.fileUrl || material.storageKey) : ""),
    [isImage, material.fileUrl, material.storageKey],
  )

  const [frame, setFrame] = useState<{ id: string; url: string | null } | null>(null)
  const [failedSrc, setFailedSrc] = useState("")

  useEffect(() => {
    if (!isVideo || !material.id) return
    let active = true
    void ensureVideoFirstFrame(material.id).then((url) => {
      if (active) setFrame({ id: material.id, url })
    })
    return () => {
      active = false
    }
  }, [isVideo, material.id])

  const videoReady = frame && frame.id === material.id
  const src = isImage ? imageSrc : videoReady ? frame.url || "" : ""
  const usableSrc = src && failedSrc !== src ? src : ""
  const loading = isVideo && !videoReady
  const failed = !loading && !usableSrc

  const label = isVideo ? "视频缩略图预览" : "图片缩略图预览"
  const content = (
    <>
      {usableSrc ? (
        <Image
          src={usableSrc}
          alt=""
          width={size}
          height={size}
          className="h-full w-full object-cover"
          unoptimized
          onError={() => setFailedSrc(usableSrc)}
        />
      ) : loading ? (
        <Loader2 className="h-4 w-4 animate-spin text-foreground/30" />
      ) : failed && isVideo ? (
        <Film className="h-4 w-4 text-foreground/25" />
      ) : (
        <ImageIcon className="h-4 w-4 text-foreground/25" />
      )}
      <span className="pointer-events-none absolute inset-0 hidden items-center justify-center bg-black/55 text-foreground/90 group-hover/thumb:flex">
        <Eye className="h-4 w-4" />
      </span>
    </>
  )

  const sharedClassName = cn(
    "group/thumb relative flex shrink-0 items-center justify-center overflow-hidden rounded-md border border-border/70 bg-zinc-950",
    className,
  )
  const style = { width: size, height: size }

  if (!onPreview) {
    return (
      <span className={sharedClassName} style={style} aria-label={label}>
        {content}
      </span>
    )
  }

  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cn(sharedClassName, "cursor-zoom-in transition-colors hover:border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/70")}
      style={style}
      onClick={() => onPreview(material)}
    >
      {content}
    </button>
  )
}