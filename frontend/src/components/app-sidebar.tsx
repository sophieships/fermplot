'use client';

import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconDatabase,
  IconFlask2,
  IconFolder,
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
import Image from 'next/image';
import Link from 'next/link';
import type * as React from 'react';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { NavData } from '@/components/nav-data';
import { NavMain } from '@/components/nav-main';
import { NavUser } from '@/components/nav-user';
import { Dialog, DialogContent, DialogTrigger } from '@/components/ui/dialog';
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
import { useCurrentUser } from '@/providers/auth-provider';
import { SettingsModal } from './modals/settings-modal';

interface NavSecondaryItem {
  title: string;
  icon: Icon;
  modalContent?: React.ReactNode;
  useKeyboardShortcutsModal?: ModalId;
}

function NavSecondaryItemButton({
  item,
  openModal,
}: {
  item: NavSecondaryItem;
  openModal: (modalId: ModalId) => void;
}): React.ReactElement | null {
  if (item.modalContent) {
    return (
      <Dialog>
        <DialogTrigger asChild>
          <SidebarMenuButton tooltip={item.title}>
            <item.icon />
            <span>{item.title}</span>
          </SidebarMenuButton>
        </DialogTrigger>
        <DialogContent>{item.modalContent}</DialogContent>
      </Dialog>
    );
  }

  if (item.useKeyboardShortcutsModal) {
    return (
      <SidebarMenuButton
        tooltip={item.title}
        onClick={() => openModal(item.useKeyboardShortcutsModal!)}
      >
        <item.icon />
        <span>{item.title}</span>
      </SidebarMenuButton>
    );
  }

  return null;
}

const data = {
  navMain: [
    {
      title: 'Dashboard',
      url: '/',
      icon: IconLayoutDashboard,
    },
    // A plain link, not a group: its only child was "Run Viewer" pointing at /runs, the
    // same destination as the parent, so the disclosure hid nothing and the child marked
    // itself active on the page the parent already led to.
    {
      title: 'Runs',
      url: '/runs',
      icon: IconRoute2,
    },
    {
      title: 'Analytics',
      url: '/analytics',
      icon: IconChartBar,
      items: [
        {
          title: 'Overview',
          url: '/analytics',
        },
        {
          title: 'Compare',
          url: '/analytics/compare',
        },
      ],
    },
    ...(featureFlags.showPlannedSurfaces
      ? [
          {
            title: 'Projects',
            url: '/projects',
            icon: IconFolder,
          },
          {
            title: 'Equipment',
            url: '/equipment',
            icon: IconFlask2,
          },
          {
            title: 'Team',
            url: '/team',
            icon: IconUsers,
          },
        ]
      : []),
  ],
  navSecondary: [
    {
      title: 'Settings',
      icon: IconSettings,
      modalContent: <SettingsModal />,
    },
    {
      title: 'Get Help',
      icon: IconHelp,
      useKeyboardShortcutsModal: 'help',
    },
    {
      title: 'Search',
      icon: IconSearch,
      useKeyboardShortcutsModal: 'search',
    },
  ] satisfies NavSecondaryItem[],
  data: [
    {
      name: 'Upload',
      url: '/upload',
      icon: IconUpload,
    },
    {
      name: 'Data Library',
      url: '/data-library',
      icon: IconDatabase,
    },
    // The metric catalog was previously reachable only through a button on the Data
    // Library placeholder page.
    {
      name: 'Metrics',
      url: '/data-library/metrics',
      icon: IconRulerMeasure,
    },
    ...(featureFlags.showPlannedSurfaces
      ? [
          {
            name: 'Reports',
            url: '/reports',
            icon: IconReport,
          },
        ]
      : []),
  ],
};

// Operator surfaces. Shown only to platform admins: the API refuses everyone
// else anyway, and a link that 403s is just a confusing link.
const adminNav = [
  {
    title: 'Access requests',
    url: '/admin/access-requests',
    icon: IconUserPlus,
  },
];

export function AppSidebar({ ...props }: React.ComponentProps<typeof Sidebar>): React.ReactElement {
  const { openModal } = useKeyboardShortcuts();
  const { principal } = useCurrentUser();
  const isPlatformAdmin = principal?.platform_roles.includes('admin') ?? false;
  // Only asked for when the answer can be shown: for anyone else the request
  // would just 403.
  const pendingCount = usePendingAccessRequestCount({ enabled: isPlatformAdmin });
  const navMain = isPlatformAdmin
    ? [...data.navMain, ...adminNav.map((item) => ({ ...item, badge: pendingCount }))]
    : data.navMain;

  return (
    <Sidebar collapsible="offcanvas" {...props}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild className="data-[slot=sidebar-menu-button]:!p-1.5">
              <Link href="/">
                <Image
                  src="/fermplot_logo.png"
                  width={20}
                  height={20}
                  alt="fermPlot logo"
                  className="!size-5"
                />
                <span className="text-base font-semibold">fermPlot</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <NavMain items={navMain} />
        <NavData items={data.data} />
        <SidebarMenu className="mt-auto">
          {data.navSecondary.map((item: NavSecondaryItem) => (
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
