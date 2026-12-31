import { IconDotsVertical, IconLogin2, IconLogout, IconRefresh } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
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
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from '@/components/ui/sidebar';
import { sessionAuthEnabled } from '@/lib/api/auth-session';
import { oidcMode } from '@/lib/auth-mode';
import { devPersonas } from '@/lib/dev-auth';
import { logError } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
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
  const { isMobile, setOpenMobile } = useSidebar();
  const [linking, setLinking] = useState(false);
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
            <Avatar shape="square">
              <AvatarFallback>!</AvatarFallback>
            </Avatar>
            <div className="grid flex-1 text-left text-sm leading-tight">
              <span className="truncate font-medium">Identity unavailable</span>
            </div>
            <IconRefresh className="ml-auto size-4" />
          </SidebarMenuButton>
        </SidebarMenuItem>
      </SidebarMenu>
    );
  }

  if (!isAuthenticated || !principal) {
    if (sessionAuthEnabled()) {
      return (
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild tooltip="Sign in">
              <Link to="/login" aria-label="Sign in">
                <Avatar shape="square">
                  <AvatarFallback>—</AvatarFallback>
                </Avatar>
                <div className="grid flex-1 text-left text-sm leading-tight">
                  <span className="truncate font-medium">Not signed in</span>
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
            <Avatar shape="square">
              <AvatarFallback>—</AvatarFallback>
            </Avatar>
            <div className="grid flex-1 text-left text-sm leading-tight">
              <span className="truncate font-medium">Not signed in</span>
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
  const canLink = oidcMode() && !principal.demo;

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        {canLink && (
          <Dialog open={linking} onOpenChange={setLinking}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Link institution account</DialogTitle>
                <DialogDescription className="sr-only">
                  Confirm your current password before continuing to your institution.
                </DialogDescription>
              </DialogHeader>
              <form className="grid gap-4" method="post" action="/api/auth/oidc/start?link=true">
                <div className="grid gap-2">
                  <Label htmlFor="link-password">Current fermPlot password</Label>
                  <Input
                    id="link-password"
                    type="password"
                    name="password"
                    autoComplete="current-password"
                    required
                  />
                </div>
                <DialogFooter>
                  <Button type="submit">Continue to institution</Button>
                </DialogFooter>
              </form>
            </DialogContent>
          </Dialog>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton
              size="lg"
              className="h-auto min-h-12 group-data-[collapsible=icon]:min-h-0"
            >
              <Avatar shape="square">
                <AvatarFallback>{principalInitials}</AvatarFallback>
              </Avatar>
              <div className="grid min-w-0 flex-1 text-left text-sm leading-tight">
                <span className="font-medium break-words">{principal.display_name}</span>
                {principal.email && (
                  <span className="text-muted-foreground truncate text-xs">{principal.email}</span>
                )}
                <span className="text-muted-foreground truncate text-xs">{workspaceLabel}</span>
              </div>
              <IconDotsVertical className="ml-auto size-4" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          {/* align="start" plus the Radix available-height cap: anchored to its bottom edge, the
              menu ran off the viewport from the sidebar footer. */}
          <DropdownMenuContent
            className="max-h-(--radix-dropdown-menu-content-available-height) w-(--radix-dropdown-menu-trigger-width) min-w-56 overflow-y-auto"
            side={isMobile ? 'top' : 'right'}
            align="start"
            sideOffset={4}
            collisionPadding={12}
          >
            <DropdownMenuLabel variant="plain">
              <div className="flex items-center gap-2 px-1 py-1.5 text-left text-sm">
                <Avatar shape="square">
                  <AvatarFallback>{principalInitials}</AvatarFallback>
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
            <DropdownMenuLabel variant="plain">
              {/* eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160) */}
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
                <DropdownMenuLabel variant="plain">
                  {/* eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160) */}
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
                    void selectWorkspace(workspaceId)
                      .then(() => setOpenMobile(false))
                      .catch((error) => {
                        logError(error);
                        toast.error('Could not switch workspace. Try again.');
                      });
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
                      (error) => {
                        logError(error);
                        toast.error('Could not switch development profile. Try again.');
                      }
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
                {canLink && (
                  <DropdownMenuItem onSelect={() => setLinking(true)}>
                    Link institution account
                  </DropdownMenuItem>
                )}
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
