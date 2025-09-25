"use client"

import { usePathname } from "next/navigation"
import { Separator } from "@/components/ui/separator"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { ThemeToggleButton } from "@/components/theme-toggle"

export function SiteHeader() {
  const pathname = usePathname()
  let pageTitle = pathname === "/" ? "Dashboard" : pathname.substring(1).replace("-", " ")
  pageTitle = pageTitle.charAt(0).toUpperCase() + pageTitle.slice(1)

  return (
    <header className="flex h-(--header-height) shrink-0 items-center gap-2 border-b transition-[width,height] ease-linear group-has-data-[collapsible=icon]/sidebar-wrapper:h-(--header-height)">
      <div className="flex w-full items-center gap-1 px-4 lg:px-6 2xl:px-8 lg:gap-2">
        <SidebarTrigger className="-ml-1" />
        <Separator
          orientation="vertical"
          className="mx-2 data-[orientation=vertical]:h-4"
        />
        <span className="font-semibold">{pageTitle}</span>
        
        {/* Spacer to push theme toggle to the right */}
        <div className="flex-1" />
        
        <ThemeToggleButton />
      </div>
    </header>
  )
}
