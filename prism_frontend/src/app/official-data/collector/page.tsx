"use client"

import { useCallback, useEffect, useState } from "react"
import { Cpu } from "lucide-react"

import { PageHeader } from "@/components/layout/page-scaffold"
import { CollectorSetupPanel } from "../components/collector-setup-panel"
import { OfficialBreadcrumb } from "../components/official-breadcrumb"
import { CollectorRunItem } from "../types"

export default function OfficialDataCollectorPage() {
  const [runs, setRuns] = useState<CollectorRunItem[]>([])
  const [loading, setLoading] = useState(true)

  const loadRuns = useCallback(async () => {
    setLoading(true)
    try {
      const runsRes = await fetch("/api/v1/official-data/runs?limit=50", { cache: "no-store" })
      const runsJson = await runsRes.json().catch(() => null)
      if (runsRes.ok && Array.isArray(runsJson?.data?.items)) {
        setRuns(runsJson.data.items)
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadRuns()
  }, [loadRuns])

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-3 py-3 md:px-5 md:py-4">
      <OfficialBreadcrumb items={[{ label: "采集中心" }]} />

      <PageHeader title="采集中心" icon={<Cpu className="h-5 w-5" />} />

      <CollectorSetupPanel
        runs={runs}
        loading={loading}
        onRefresh={() => void loadRuns()}
      />
    </div>
  )
}
