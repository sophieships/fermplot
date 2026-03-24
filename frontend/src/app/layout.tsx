import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import './globals.css';
import { AppSidebar } from '@/components/app-sidebar';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { KeyboardShortcutsProvider } from '@/components/keyboard-shortcuts-provider';
import { KeyboardShortcutsModal } from '@/components/modals/keyboard-shortcuts-modal';
import { SearchModal } from '@/components/modals/search-modal';
import { QueryProvider } from '@/components/query-provider';
import { SiteHeader } from '@/components/site-header';
import { ThemeProvider } from '@/components/theme-provider';
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar';
import { AuthProvider } from '@/providers/auth-provider';

const geistSans = Geist({
  variable: '--font-geist-sans',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

export const metadata: Metadata = {
  title: 'fermPlot',
  description: 'fermPlot',
  icons: {
    icon: { url: '/fermplot_logo.png' },
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${geistSans.variable} ${geistMono.variable} antialiased`}>
        <ThemeProvider
          attribute="class"
          defaultTheme="system"
          enableSystem
          disableTransitionOnChange
        >
          <QueryProvider>
            <AuthProvider>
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
            </AuthProvider>
          </QueryProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
