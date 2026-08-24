'use client';

import { IconDotsVertical, IconLogin2, IconLogout, IconRefresh } from '@tabler/icons-react';
import Link from 'next/link';

import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from '@/components/ui/sidebar';
import { sessionAuthEnabled } from '@/lib/api/auth-session';
import { devPersonas } from '@/lib/dev-auth';
import { useCurrentUser } from '@/providers/auth-provider';

function initials(displayName: string): string {
  const letters = displayName
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join('');
  return letters || 'FP';
}

export function NavUser(): React.ReactElement {
  const { isMobile } = useSidebar();
  const {
    activeDevPersona,
    devPersonaSelectionEnabled,
    error,
    isAuthenticated,
    isLoading,
    isSwitching,
    principal,
    retry,
    selectDevPersona,
    selectWorkspace,
    signOut,
  } = useCurrentUser();

  if (isLoading) {
    return (
      <SidebarMenu>
        <SidebarMenuItem>
          <SidebarMenuButton size="lg" disabled aria-label="Loading profile">
            <span className="bg-sidebar-accent size-8 animate-pulse rounded-lg" />
            <span className="bg-sidebar-accent h-3 w-28 animate-pulse rounded" />
          </SidebarMenuButton>
        </SidebarMenuItem>
      </SidebarMenu>
    );
  }

  if (error) {
    return (
      <SidebarMenu>
        <SidebarMenuItem>
          <SidebarMenuButton
            size="lg"
            onClick={retry}
            tooltip="Retry identity"
            aria-label="Retry identity"
          >
            <Avatar className="size-8 rounded-lg">
              <AvatarFallback className="rounded-lg">!</AvatarFallback>
            </Avatar>
            <div className="grid flex-1 text-left text-sm leading-tight">
              <span className="truncate font-medium">Identity unavailable</span>
              <span className="text-muted-foreground truncate text-xs">Select to retry</span>
            </div>
            <IconRefresh className="ml-auto size-4" />
          </SidebarMenuButton>
        </SidebarMenuItem>
      </SidebarMenu>
    );
  }

  if (!isAuthenticated || !principal) {
    // Under cookie sessions the remedy is one click away; in the other modes
    // there is nothing a person can do from here, so the row stays inert.
    if (sessionAuthEnabled()) {
      return (
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild tooltip="Sign in">
              <Link href="/login" aria-label="Sign in">
                <Avatar className="size-8 rounded-lg">
                  <AvatarFallback className="rounded-lg">—</AvatarFallback>
                </Avatar>
                <div className="grid flex-1 text-left text-sm leading-tight">
                  <span className="truncate font-medium">Not signed in</span>
                  <span className="text-muted-foreground truncate text-xs">Sign in</span>
                </div>
                <IconLogin2 className="ml-auto size-4" />
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      );
    }
    return (
      <SidebarMenu>
        <SidebarMenuItem>
          <SidebarMenuButton size="lg" disabled aria-label="Not signed in">
            <Avatar className="size-8 rounded-lg">
              <AvatarFallback className="rounded-lg">—</AvatarFallback>
            </Avatar>
            <div className="grid flex-1 text-left text-sm leading-tight">
              <span className="truncate font-medium">Not signed in</span>
              <span className="text-muted-foreground truncate text-xs">
                Authentication required
              </span>
            </div>
          </SidebarMenuButton>
        </SidebarMenuItem>
      </SidebarMenu>
    );
  }

  const workspaceLabel =
    principal.active_workspace?.name ??
    (principal.context_required ? 'Choose a workspace' : 'No workspace access');
  const principalInitials = initials(principal.display_name);

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton
              size="lg"
              className="h-auto min-h-12 data-[state=open]:bg-sidebar-accent data-[state=open]:text-sidebar-accent-foreground"
            >
              <Avatar className="size-8 rounded-lg">
                <AvatarFallback className="bg-sidebar-primary text-sidebar-primary-foreground rounded-lg text-xs font-semibold">
                  {principalInitials}
                </AvatarFallback>
              </Avatar>
              <div className="grid flex-1 text-left text-sm leading-tight">
                <span className="truncate font-medium">{principal.display_name}</span>
                {principal.email && (
                  <span className="text-muted-foreground truncate text-xs">{principal.email}</span>
                )}
                <span className="text-muted-foreground truncate text-xs">{workspaceLabel}</span>
              </div>
              <IconDotsVertical className="ml-auto size-4" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          {/* The trigger sits in the sidebar footer, so a menu anchored to its bottom
              edge ran off the viewport and covered the trigger it belongs to. Anchored to
              the trigger's start instead, kept a gutter away from the window edges, and
              capped at the space Radix measured so a long workspace list scrolls inside
              the menu rather than past the screen. */}
          <DropdownMenuContent
            className="max-h-(--radix-dropdown-menu-content-available-height) w-(--radix-dropdown-menu-trigger-width) min-w-56 overflow-y-auto rounded-lg"
            side={isMobile ? 'top' : 'right'}
            align="start"
            sideOffset={4}
            collisionPadding={12}
          >
            <DropdownMenuLabel className="p-0 font-normal">
              <div className="flex items-center gap-2 px-1 py-1.5 text-left text-sm">
                <Avatar className="size-8 rounded-lg">
                  <AvatarFallback className="rounded-lg text-xs font-semibold">
                    {principalInitials}
                  </AvatarFallback>
                </Avatar>
                <div className="grid flex-1 text-left text-sm leading-tight">
                  <span className="truncate font-medium">{principal.display_name}</span>
                  {principal.email && (
                    <span className="text-muted-foreground truncate text-xs">
                      {principal.email}
                    </span>
                  )}
                </div>
              </div>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuLabel className="font-normal">
              <span className="text-muted-foreground block text-[11px] font-medium uppercase tracking-wide">
                Workspace
              </span>
              <span className="mt-1 block truncate">{workspaceLabel}</span>
              {principal.active_workspace && (
                <span className="text-muted-foreground block text-xs capitalize">
                  {principal.active_workspace.role}
                </span>
              )}
            </DropdownMenuLabel>
            {principal.platform_roles.length > 0 && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel className="font-normal">
                  <span className="text-muted-foreground block text-[11px] font-medium uppercase tracking-wide">
                    Platform role
                  </span>
                  <span className="mt-1 block capitalize">
                    {principal.platform_roles.join(', ')}
                  </span>
                </DropdownMenuLabel>
              </>
            )}
            {principal.workspaces.length > 1 && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel>Switch workspace</DropdownMenuLabel>
                <DropdownMenuRadioGroup
                  value={principal.active_workspace?.id ?? ''}
                  onValueChange={(workspaceId) => {
                    void selectWorkspace(workspaceId).catch(() => undefined);
                  }}
                >
                  {principal.workspaces.map((workspace) => (
                    <DropdownMenuRadioItem
                      key={workspace.id}
                      value={workspace.id}
                      disabled={isSwitching}
                    >
                      <span className="min-w-0">
                        <span className="block truncate">{workspace.name}</span>
                        <span className="text-muted-foreground block text-xs capitalize">
                          {workspace.role}
                        </span>
                      </span>
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </>
            )}
            {devPersonaSelectionEnabled && activeDevPersona && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel>Development profile</DropdownMenuLabel>
                <DropdownMenuRadioGroup
                  value={activeDevPersona}
                  onValueChange={(personaKey) => {
                    void selectDevPersona(personaKey as (typeof devPersonas)[number]['key']).catch(
                      () => undefined
                    );
                  }}
                >
                  {devPersonas.map((persona) => (
                    <DropdownMenuRadioItem
                      key={persona.key}
                      value={persona.key}
                      disabled={isSwitching}
                    >
                      {persona.label}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </>
            )}
            {sessionAuthEnabled() && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onSelect={() => {
                    void signOut();
                  }}
                >
                  <IconLogout />
                  Sign out
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
