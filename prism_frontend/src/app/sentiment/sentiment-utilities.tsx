"use client"

import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"

const labels: Record<string, string> = {
  douyin: "抖音", xiaohongshu: "小红书", kuaishou: "快手", bilibili: "哔哩哔哩",
  tiktok: "TikTok", xingtu: "巨量星图", xiaohongshu_pgy: "小红书蒲公英",
}

type LinkItem = { platform: string | null; kind: string; url: string | null; note: string }
type WordItem = { group: string; keyword: string; source: "rule" }

async function invoke<T>(name: "links" | "keywords", body: object): Promise<T[]> {
  const response = await fetch(`/api/v1/sentiment/utilities/${name}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  })
  const result = await response.json().catch(() => null)
  if (!response.ok || !result?.success) {
    throw new Error(typeof result?.error === "string" ? result.error : "工具暂不可用")
  }
  return result.data.items
}

export function SentimentUtilities({ onKeyword }: { onKeyword: (word: string) => string }) {
  const [links, setLinks] = useState("")
  const [seed, setSeed] = useState("")
  const [linkItems, setLinkItems] = useState<LinkItem[]>([])
  const [words, setWords] = useState<WordItem[]>([])
  const [busy, setBusy] = useState<"links" | "keywords" | null>(null)
  const [notice, setNotice] = useState("")

  async function run(kind: "links" | "keywords") {
    if (busy) return
    setNotice("")
    setBusy(kind)
    try {
      if (kind === "links") {
        setLinkItems([])
        setLinkItems(await invoke<LinkItem>("links", { text: links }))
      } else {
        setWords([])
        setWords(await invoke<WordItem>("keywords", { seed: seed.trim() }))
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "工具暂不可用")
    } finally {
      setBusy(null)
    }
  }

  return (
    <details className="rounded-xl border border-border bg-card/60 p-4">
      <summary className="cursor-pointer text-sm font-semibold">采集工具 · 链接转换 / 关键词拓展</summary>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <section className="space-y-2">
          <Label htmlFor="sentiment-share-text">链接转换</Label>
          <p className="text-xs text-muted-foreground">粘贴分享文案；识别公开作品与商业后台。不会访问链接，还没展开短链。</p>
          <Textarea id="sentiment-share-text" value={links} onChange={(e) => setLinks(e.target.value)} maxLength={6000} />
          <Button size="sm" variant="outline" disabled={busy !== null || !links.trim()} onClick={() => void run("links")}>转换链接</Button>
          {linkItems.map((item, index) => (
            <div key={index} className="rounded border border-border p-2 text-xs">
              <b>{labels[item.platform || ""] || "未知平台"}</b> · {item.note}
              {item.url && <a className="block break-all underline" href={item.url} target="_blank" rel="noreferrer">{item.url}</a>}
            </div>
          ))}
        </section>
        <section className="space-y-2">
          <Label htmlFor="sentiment-seed-word">关键词拓展</Label>
          <p className="text-xs text-muted-foreground">生成口碑、售后和购买方向的规则词，不是平台热搜。点击只加到待抓关键词，不会开始采集。</p>
          <Input id="sentiment-seed-word" value={seed} onChange={(e) => setSeed(e.target.value)} maxLength={80} />
          <Button size="sm" variant="outline" disabled={busy !== null || !seed.trim()} onClick={() => void run("keywords")}>生成候选词</Button>
          <div className="flex flex-wrap gap-1">
            {words.map((word) => <Button key={word.keyword} size="sm" variant="outline" onClick={() => setNotice(onKeyword(word.keyword))}>{word.group} · {word.keyword}</Button>)}
          </div>
        </section>
      </div>
      {notice && <p role="status" className="mt-3 text-xs">{notice}</p>}
    </details>
  )
}
