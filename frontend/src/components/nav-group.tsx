'use client';

import type { Icon } from '@tabler/icons-react';
import { Link, type LinkProps } from '@tanstack/react-router';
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
  url: NonNullable<LinkProps['to']>;
  icon: Icon;
  badge?: number | null;
}

export interface NavGroupProps {
  label?: string;
  items: NavItem[];
  activeUrl?: string | null;
}

const BADGE_CAP = 99;

const GROUP_LABEL_CLASS =
  // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
  'text-muted-foreground font-mono text-[10.5px] tracking-[0.06em] uppercase';

const ACTIVE_ITEM_CLASS = 'data-[active=true]:[&>svg]:text-primary';

function formatBadge(count: number): string {
  return count > BADGE_CAP ? `${BADGE_CAP}+` : String(count);
}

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
                <Link to={item.url} activeOptions={{ exact: true }}>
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
