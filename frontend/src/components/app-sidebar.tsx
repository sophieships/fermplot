import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconChartHistogram,
  IconDatabase,
  IconFileSettings,
  IconFlask,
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
} from '@tabler/icons-react';
import { Link, useLocation, useRouter } from '@tanstack/react-router';
import * as React from 'react';
import { FermplotMark } from '@/components/brand/fermplot-mark';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { NavGroup, type NavItem } from '@/components/nav-group';
import { NavUser } from '@/components/nav-user';
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from '@/components/ui/sidebar';
import { usePendingAccessRequestCount } from '@/hooks/use-pending-access-request-count';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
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
function NavSecondaryItemButton({ item }: { item: NavSecondaryItem }): React.ReactElement {
  const { openModal, preloadModal } = useKeyboardShortcuts();
  return (
    <SidebarMenuButton
      tooltip={item.title}
      onMouseEnter={() => preloadModal(item.modalId)}
      onFocus={() => preloadModal(item.modalId)}
      onClick={() => openModal(item.modalId)}
    >
      <item.icon />
      <span>{item.title}</span>
    </SidebarMenuButton>
  );
}

const dailyItems: NavItem[] = [
  { title: 'Dashboard', url: '/', icon: IconLayoutDashboard },
  { title: 'Upload', url: '/upload', icon: IconUpload },
  { title: 'Runs', url: '/runs', icon: IconRoute2 },
  { title: 'Compare', url: '/analytics/compare', icon: IconGitCompare },
];

const analyzeItems: NavItem[] = [
  { title: 'Experiments', url: '/experiments', icon: IconFlask },
  { title: 'Analytics', url: '/analytics', icon: IconChartBar },
];
const artifactItems: NavItem[] = [
  { title: 'Artifacts', url: '/artifacts', icon: IconChartHistogram },
  { title: 'Boards', url: '/boards', icon: IconLayoutBoard },
];

const setupItems: NavItem[] = [
  { title: 'Data library', url: '/data-library', icon: IconDatabase },
  { title: 'Metrics', url: '/data-library/metrics', icon: IconRulerMeasure },
  { title: 'Source profiles', url: '/data-library/source-profiles', icon: IconFileSettings },
];

const navSecondary: NavSecondaryItem[] = [
  { title: 'Settings', icon: IconSettings, modalId: 'settings' },
  { title: 'Get help', icon: IconHelp, modalId: 'help' },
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
      items: dailyItems,
    },
    {
      key: 'analyze',
      label: 'Analyze',
      items: [
        ...analyzeItems,
        ...(artifactsEnabled ? artifactItems : []),
        ...(reportsEnabled
          ? [{ title: 'Reports', url: '/reports' as const, icon: IconReport }]
          : []),
      ],
    },
    {
      key: 'setup',
      label: 'Setup',
      items: setupItems,
    },
  ];

  if (isPlatformAdmin) {
    groups.push({
      key: 'admin',
      label: 'Admin',
      items: [
        {
          title: 'Access requests',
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
  const { openMobile, setOpenMobile } = useSidebar();
  const router = useRouter();
  React.useEffect(() => {
    if (!openMobile) return;
    return router.subscribe('onResolved', () => setOpenMobile(false));
  }, [openMobile, router, setOpenMobile]);
  const { principal } = useCurrentUser();
  const pathname = useLocation({ select: (location) => location.pathname });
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
    <Sidebar collapsible="icon" {...props}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild>
              <Link to="/">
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
        <SidebarGroup className="mt-auto">
          <SidebarMenu>
            {navSecondary.map((item) => (
              <SidebarMenuItem key={item.title}>
                <NavSecondaryItemButton item={item} />
              </SidebarMenuItem>
            ))}
          </SidebarMenu>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter>
        <NavUser />
      </SidebarFooter>
    </Sidebar>
  );
}
