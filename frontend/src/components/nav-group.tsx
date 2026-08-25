'use client';

import type { Icon } from '@tabler/icons-react';
import Link from 'next/link';

import {
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
} from '@/components/ui/sidebar';

export interface NavItem {
  title: string;
  url: string;
  icon: Icon;
  /** A count to show beside the item; nothing is rendered for 0 or null. */
  badge?: number | null;
}

export interface NavGroupProps {
  /** The group's name. Omitted for the top group, which needs no heading. */
  label?: string;
  items: NavItem[];
  /** The url of the item the current route belongs to — see `activeNavUrl`. */
  activeUrl?: string | null;
}

const BADGE_CAP = 99;

/**
 * Uppercase mono at 10.5px with 0.06em tracking: the group heading has to read as a label
 * rather than as another destination, and the mono face is the same one the product uses
 * for ids and units, so the chrome and the data share a voice.
 */
const GROUP_LABEL_CLASS =
  'text-muted-foreground font-mono text-[10.5px] tracking-[0.06em] uppercase';

/**
 * The active item wears the sidebar accent wash from `SidebarMenuButton`; the icon goes
 * teal on top of it, which is the one place `--primary` appears in the nav.
 */
const ACTIVE_ITEM_CLASS = 'data-[active=true]:[&>svg]:text-primary';

function formatBadge(count: number): string {
  return count > BADGE_CAP ? `${BADGE_CAP}+` : String(count);
}

/** One labelled band of the sidebar: Analyze, Data, Admin, or the unlabelled top group. */
export function NavGroup({ label, items, activeUrl }: NavGroupProps): React.ReactElement {
  return (
    <SidebarGroup>
      {label ? <SidebarGroupLabel className={GROUP_LABEL_CLASS}>{label}</SidebarGroupLabel> : null}
      <SidebarGroupContent>
        <SidebarMenu>
          {items.map((item) => (
            <SidebarMenuItem key={item.url}>
              <SidebarMenuButton
                asChild
                tooltip={item.title}
                isActive={item.url === activeUrl}
                className={ACTIVE_ITEM_CLASS}
              >
                <Link href={item.url}>
                  <item.icon />
                  <span>{item.title}</span>
                </Link>
              </SidebarMenuButton>
              {item.badge ? (
                <SidebarMenuBadge
                  role="status"
                  aria-label={`${item.badge} pending`}
                  className="bg-primary text-primary-foreground"
                >
                  {formatBadge(item.badge)}
                </SidebarMenuBadge>
              ) : null}
            </SidebarMenuItem>
          ))}
        </SidebarMenu>
      </SidebarGroupContent>
    </SidebarGroup>
  );
}
