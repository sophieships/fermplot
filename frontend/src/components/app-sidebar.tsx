'use client';

import type { Icon } from '@tabler/icons-react';
import {
  IconChartBar,
  IconChecklist,
  IconDatabase,
  IconFlask2,
  IconFolder,
  IconHelp,
  IconLayoutDashboard,
  IconReport,
  IconRoute2,
  IconSearch,
  IconSettings,
  IconUpload,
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
import type { ModalId } from '@/lib/keyboard-shortcuts';
import { HelpModal } from './modals/help-modal';
import { SettingsModal } from './modals/settings-modal';

interface NavSecondaryItem {
  title: string;
  icon: Icon;
  url?: string;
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

  if (item.url) {
    return (
      <SidebarMenuButton asChild tooltip={item.title}>
        <Link href={item.url}>
          <item.icon />
          <span>{item.title}</span>
        </Link>
      </SidebarMenuButton>
    );
  }

  return null;
}

const data = {
  user: {
    name: 'fermPlot User',
    email: 'user@example.com',
    avatar: '/user-avatar.svg',
  },
  navMain: [
    {
      title: 'Dashboard',
      url: '/',
      icon: IconLayoutDashboard,
    },
    {
      title: 'Projects',
      url: '/projects',
      icon: IconFolder,
    },
    {
      title: 'Runs',
      url: '/runs',
      isActive: false,
      icon: IconRoute2,
      items: [
        {
          title: 'Run Viewer',
          url: '/runs',
        },
        {
          title: 'Run Builder',
          url: '#',
        },
        {
          title: 'Run Templates',
          url: '#',
        },
      ],
    },
    {
      title: 'Protocols',
      url: '#',
      icon: IconChecklist,
      items: [
        {
          title: 'Unit Operations',
          url: '#',
        },
        {
          title: 'Assays',
          url: '#',
        },
        {
          title: 'Batch Recipes',
          url: '#',
        },
        {
          title: 'Media Recipes',
          url: '#',
        },
      ],
    },
    {
      title: 'Equipment',
      url: '/equipment',
      icon: IconFlask2,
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
    {
      title: 'Team',
      url: '/team',
      icon: IconUsers,
    },
  ],
  navSecondary: [
    {
      title: 'Settings',
      url: '/settings',
      icon: IconSettings,
      modalContent: <SettingsModal />,
    },
    {
      title: 'Get Help',
      url: '/help',
      icon: IconHelp,
      modalContent: <HelpModal />,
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
    {
      name: 'Reports',
      url: '/reports',
      icon: IconReport,
    },
  ],
};

export function AppSidebar({ ...props }: React.ComponentProps<typeof Sidebar>): React.ReactElement {
  const { openModal } = useKeyboardShortcuts();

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
        <NavMain items={data.navMain} />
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
        <NavUser user={data.user} />
      </SidebarFooter>
    </Sidebar>
  );
}
