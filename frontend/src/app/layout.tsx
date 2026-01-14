import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { AppSidebar } from "@/components/app-sidebar";
import { KeyboardShortcutsProvider } from "@/components/keyboard-shortcuts-provider";
import { KeyboardShortcutsModal } from "@/components/modals/keyboard-shortcuts-modal";
import { SearchModal } from "@/components/modals/search-modal";
import { SiteHeader } from "@/components/site-header";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { ThemeProvider } from "@/components/theme-provider";
import { FeatureErrorBoundary } from "@/components/feature-error-boundary";
import { QueryProvider } from "@/components/query-provider";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "fermPlot",
  description: "fermPlot",
  icons: {
    icon: { url: "/fermplot_logo.png" },
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body
        className={`${geistSans.variable} ${geistMono.variable} antialiased`}
      >
        <ThemeProvider
          attribute="class"
          defaultTheme="system"
          enableSystem
          disableTransitionOnChange
        >
          <QueryProvider>
            <SidebarProvider>
            <KeyboardShortcutsProvider>
              <AppSidebar variant="inset" />
              <SidebarInset>
                <SiteHeader />
                <FeatureErrorBoundary featureName="Application">
                  {children}
                </FeatureErrorBoundary>
              </SidebarInset>
              <KeyboardShortcutsModal />
              <SearchModal />
            </KeyboardShortcutsProvider>
          </SidebarProvider>
          </QueryProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
