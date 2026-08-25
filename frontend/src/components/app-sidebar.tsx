'use client';

import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconDatabase,
  IconFlask2,
  IconFolder,
  IconGitCompare,
  IconHelp,
  IconLayoutDashboard,
  IconReport,
  IconRoute2,
  IconRulerMeasure,
  IconSearch,
  IconSettings,
  IconUpload,
  IconUserPlus,
  IconUsers,
} from '@tabler/icons-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import type * as React from 'react';
import { FermplotMark } from '@/components/brand/fermplot-mark';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { NavGroup, type NavItem } from '@/components/nav-group';
import { NavUser } from '@/components/nav-user';
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from '@/components/ui/sidebar';
import { usePendingAccessRequestCount } from '@/features/access-requests/hooks/use-access-requests';
import { featureFlags } from '@/lib/feature-flags';
import type { ModalId } from '@/lib/keyboard-shortcuts';
import { activeNavUrl } from '@/lib/nav-active';
import { useCurrentUser } from '@/providers/auth-provider';

interface NavSecondaryItem {
  title: string;
  icon: Icon;
  modalId: ModalId;
}

interface NavGroupSpec {
  key: string;
  label?: string;
  items: NavItem[];
}

// Every secondary item opens a dialog through the shared registry. Settings used to be
// an inline `<Dialog>` here instead, which meant two modal layers could be open at once
// -- see KeyboardShortcutsProvider for what that cost.
function NavSecondaryItemButton({
  item,
  openModal,
}: {
  item: NavSecondaryItem;
  openModal: (modalId: ModalId) => void;
}): React.ReactElement {
  return (
    <SidebarMenuButton tooltip={item.title} onClick={() => openModal(item.modalId)}>
      <item.icon />
      <span>{item.title}</span>
    </SidebarMenuButton>
  );
}

// Surfaces that do not exist yet. They render "coming soon" pages, so they stay behind the
// flag and sit with Dashboard rather than inside a working group.
const plannedPrimary: NavItem[] = [
  { title: 'Projects', url: '/projects', icon: IconFolder },
  { title: 'Equipment', url: '/equipment', icon: IconFlask2 },
  { title: 'Team', url: '/team', icon: IconUsers },
];
const plannedData: NavItem[] = [{ title: 'Reports', url: '/reports', icon: IconReport }];

// Analytics used to be a disclosure whose children were Overview (the same destination as
// its parent) and Compare. Compare is a surface in its own right, so the three analysis
// destinations are three siblings under one heading -- no disclosure to open, and no child
// that leads where its parent already led.
const analyzeItems: NavItem[] = [
  { title: 'Runs', url: '/runs', icon: IconRoute2 },
  { title: 'Compare', url: '/analytics/compare', icon: IconGitCompare },
  { title: 'Analytics', url: '/analytics', icon: IconChartBar },
];

const dataItems: NavItem[] = [
  { title: 'Upload', url: '/upload', icon: IconUpload },
  { title: 'Data Library', url: '/data-library', icon: IconDatabase },
  // The metric catalog was previously reachable only through a button on the Data
  // Library placeholder page.
  { title: 'Metrics', url: '/data-library/metrics', icon: IconRulerMeasure },
];

const navSecondary: NavSecondaryItem[] = [
  { title: 'Settings', icon: IconSettings, modalId: 'settings' },
  { title: 'Get Help', icon: IconHelp, modalId: 'help' },
  { title: 'Search', icon: IconSearch, modalId: 'search' },
];

/**
 * The nav, in the order it is read.
 *
 * Operator surfaces are shown only to platform admins: the API refuses everyone else
 * anyway, and a link that 403s is just a confusing link.
 */
function navGroups(isPlatformAdmin: boolean, pendingCount: number | null): NavGroupSpec[] {
  const groups: NavGroupSpec[] = [
    {
      key: 'primary',
      items: [
        { title: 'Dashboard', url: '/', icon: IconLayoutDashboard },
        ...(featureFlags.showPlannedSurfaces ? plannedPrimary : []),
      ],
    },
    { key: 'analyze', label: 'Analyze', items: analyzeItems },
    {
      key: 'data',
      label: 'Data',
      items: [...dataItems, ...(featureFlags.showPlannedSurfaces ? plannedData : [])],
    },
  ];

  if (isPlatformAdmin) {
    groups.push({
      key: 'admin',
      label: 'Admin',
      items: [
        {
          // Title case, matching the breadcrumb the header builds for the same route:
          // the two labels for one destination have to agree.
          title: 'Access Requests',
          url: '/admin/access-requests',
          icon: IconUserPlus,
          badge: pendingCount,
        },
      ],
    });
  }

  return groups;
}

export function AppSidebar({ ...props }: React.ComponentProps<typeof Sidebar>): React.ReactElement {
  const { openModal } = useKeyboardShortcuts();
  const { principal } = useCurrentUser();
  const pathname = usePathname();
  const isPlatformAdmin = principal?.platform_roles.includes('admin') ?? false;
  // Only asked for when the answer can be shown: for anyone else the request
  // would just 403.
  const pendingCount = usePendingAccessRequestCount({ enabled: isPlatformAdmin });
  const groups = navGroups(isPlatformAdmin, pendingCount);
  const activeUrl = activeNavUrl(
    pathname,
    groups.flatMap((group) => group.items.map((item) => item.url))
  );

  return (
    <Sidebar collapsible="offcanvas" {...props}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild className="data-[slot=sidebar-menu-button]:!p-1.5">
              <Link href="/">
                <FermplotMark className="!size-5" />
                <span className="text-base font-semibold">fermPlot</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        {groups.map((group) => (
          <NavGroup key={group.key} label={group.label} items={group.items} activeUrl={activeUrl} />
        ))}
        <SidebarMenu className="mt-auto">
          {navSecondary.map((item) => (
            <SidebarMenuItem key={item.title}>
              <NavSecondaryItemButton item={item} openModal={openModal} />
            </SidebarMenuItem>
          ))}
        </SidebarMenu>
      </SidebarContent>
      <SidebarFooter>
        <NavUser />
      </SidebarFooter>
    </Sidebar>
  );
}
