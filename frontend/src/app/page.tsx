import { Metadata } from "next"
import { StatsCards } from "@/components/dashboard/stats-cards"
import { QuickActions } from "@/components/dashboard/quick-actions"
import { UsageChart } from "@/components/dashboard/usage-chart"
import { RecentActivity } from "@/components/dashboard/recent-activity"

export const metadata: Metadata = {
  title: "Dashboard | fermPlot",
  description: "Bioprocess data analysis platform dashboard",
}

export default function DashboardPage() {
  return (
    <div className="flex-1 space-y-4 p-4 md:p-8 pt-6">
      <div className="flex items-center justify-between space-y-2">
        <h2 className="text-3xl font-bold tracking-tight">Dashboard</h2>
      </div>
      <div className="space-y-4">
        <StatsCards />
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-7">
          <UsageChart />
          <RecentActivity />
        </div>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-7">
           <QuickActions />
        </div>
      </div>
    </div>
  )
}
