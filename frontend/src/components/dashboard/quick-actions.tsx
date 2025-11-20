"use client"

import Link from "next/link"
import {
  IconChartBar,
  IconFlask2,
  IconRoute2,
  IconUpload,
} from "@tabler/icons-react"

import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"

export function QuickActions() {
  return (
    <Card className="col-span-full lg:col-span-2">
      <CardHeader>
        <CardTitle>Quick Actions</CardTitle>
        <CardDescription>
          Common tasks and operations
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        <Button asChild variant="outline" className="h-20 flex-col gap-2">
          <Link href="/upload">
            <IconUpload className="h-6 w-6" />
            Upload Data
          </Link>
        </Button>
        <Button asChild variant="outline" className="h-20 flex-col gap-2">
          <Link href="/runs">
            <IconRoute2 className="h-6 w-6" />
            New Run
          </Link>
        </Button>
        <Button asChild variant="outline" className="h-20 flex-col gap-2">
          <Link href="/analytics">
            <IconChartBar className="h-6 w-6" />
            Analytics
          </Link>
        </Button>
        <Button asChild variant="outline" className="h-20 flex-col gap-2">
          <Link href="/equipment">
            <IconFlask2 className="h-6 w-6" />
            Equipment
          </Link>
        </Button>
      </CardContent>
    </Card>
  )
}

