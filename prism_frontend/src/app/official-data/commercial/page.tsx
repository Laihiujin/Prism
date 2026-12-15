"use client"

import { useState } from "react"
import { Database, Monitor } from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { Button } from "@/components/ui/button"
import { CommercialApiPanel } from "../components/commercial-api-panel"
import { CommercialBrowserPanel } from "../components/commercial-browser-panel"
import { OfficialBreadcrumb } from "../components/official-breadcrumb"

export default function OfficialDataCommercialPage() {
  const [mode, setMode] = useState<"browser" | "tikhub">("browser")

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <OfficialBreadcrumb items={[{ label: "商业数据" }]} />

      <PageHeader
        title="商业数据"
        icon={<Database className="h-5 w-5" />}
        actions={
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant={mode === "browser" ? "default" : "outline"}
              onClick={() => setMode("browser")}
            >
              <Monitor className="mr-1.5 h-3.5 w-3.5" />
              自有登录态直采（推荐）
            </Button>
            <Button
              size="sm"
              variant={mode === "tikhub" ? "default" : "outline"}
              onClick={() => setMode("tikhub")}
            >
              <Database className="mr-1.5 h-3.5 w-3.5" />
              TikHub 公开接口（备用）
            </Button>
          </div>
        }
      />

      {mode === "browser" ? <CommercialBrowserPanel /> : <CommercialApiPanel />}
    </div>
  )
}
