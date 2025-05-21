"use client";
import { AppSidebar } from "@/components/app-sidebar"
import { SiteHeader } from "@/components/site-header"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { PlotlyChartWrapper } from "@/components/plotly-chart-wrapper"
import dynamic from "next/dynamic"

import data from "./data.json"

// Define the type for the new data structure
interface PlotlyData {
  category: string
  value1: number
  value2: number
  text1: string
  text2: string
}

const DynamicDataTable = dynamic(() => import("@/components/data-table").then(mod => mod.DataTable), { ssr: false })

export default function Page() {
  // Explicitly type the imported data
  const chartData: PlotlyData[] = data

  return (
    <SidebarProvider>
      <AppSidebar variant="inset" />
      <SidebarInset>
        <SiteHeader />
        <div className="flex flex-1 flex-col">
          <div className="@container/main flex flex-1 flex-col gap-2">
            <div className="flex flex-col gap-4 py-4 md:gap-6 md:py-6">
              <div className="h-[400px] px-4 lg:px-6">
                <PlotlyChartWrapper data={chartData} />
              </div>
              <DynamicDataTable data={chartData} />
            </div>
          </div>
        </div>
      </SidebarInset>
    </SidebarProvider>
  )
}