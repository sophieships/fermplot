'use client';

import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconChartHistogram,
  IconDatabase,
  IconFlask,
  IconFlask2,
  IconFolder,
  IconGitCompare,
  IconHelp,
  IconLayoutBoard,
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
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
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

// Every secondary item opens a dialog through the registry: an inline Dialog here opened
// two modal layers at once (see KeyboardShortcutsProvider).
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

const plannedPrimary: NavItem[] = [
  { title: 'Projects', url: '/projects', icon: IconFolder },
  { title: 'Equipment', url: '/equipment', icon: IconFlask2 },
  { title: 'Team', url: '/team', icon: IconUsers },
];
const reportItems: NavItem[] = [{ title: 'Reports', url: '/reports', icon: IconReport }];

const analyzeItems: NavItem[] = [
  { title: 'Experiments', url: '/experiments', icon: IconFlask },
  { title: 'Runs', url: '/runs', icon: IconRoute2 },
  { title: 'Compare', url: '/analytics/compare', icon: IconGitCompare },
  { title: 'Analytics', url: '/analytics', icon: IconChartBar },
];
const artifactItems: NavItem[] = [
  { title: 'Artifacts', url: '/artifacts', icon: IconChartHistogram },
  { title: 'Boards', url: '/boards', icon: IconLayoutBoard },
];

const dataItems: NavItem[] = [
  { title: 'Upload', url: '/upload', icon: IconUpload },
  { title: 'Data Library', url: '/data-library', icon: IconDatabase },
  { title: 'Metrics', url: '/data-library/metrics', icon: IconRulerMeasure },
];

const navSecondary: NavSecondaryItem[] = [
  { title: 'Settings', icon: IconSettings, modalId: 'settings' },
  { title: 'Get Help', icon: IconHelp, modalId: 'help' },
  { title: 'Search', icon: IconSearch, modalId: 'search' },
];

/**
 * The nav groups in reading order; operator surfaces only for platform admins, and the
 * saved-evidence surfaces only while the workspace runs the artifacts capability.
 */
function navGroups(
  isPlatformAdmin: boolean,
  artifactsEnabled: boolean,
  reportsEnabled: boolean,
  pendingCount: number | null
): NavGroupSpec[] {
  const groups: NavGroupSpec[] = [
    {
      key: 'primary',
      items: [
        { title: 'Dashboard', url: '/', icon: IconLayoutDashboard },
        ...(featureFlags.showPlannedSurfaces ? plannedPrimary : []),
      ],
    },
    {
      key: 'analyze',
      label: 'Analyze',
      items: [...analyzeItems, ...(artifactsEnabled ? artifactItems : [])],
    },
    {
      key: 'data',
      label: 'Data',
      items: [...dataItems, ...(reportsEnabled ? reportItems : [])],
    },
  ];

  if (isPlatformAdmin) {
    groups.push({
      key: 'admin',
      label: 'Admin',
      items: [
        {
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
  const pendingCount = usePendingAccessRequestCount({ enabled: isPlatformAdmin });
  const capabilities = useSessionCapabilities();
  const groups = navGroups(
    isPlatformAdmin,
    capabilities.enabled('artifacts'),
    !capabilities.isLoading && !capabilities.error && capabilities.enabled('reports'),
    pendingCount
  );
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
