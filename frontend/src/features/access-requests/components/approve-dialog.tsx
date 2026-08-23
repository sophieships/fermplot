'use client';

import { type FormEvent, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type {
  AccessRequest,
  ApproveAccessRequestBody,
} from '@/lib/validation/access-request.schema';

export function defaultWorkspaceName(request: AccessRequest): string {
  return request.organization?.trim() || `${request.display_name}'s Lab`;
}

export function ApproveDialog({
  request,
  submitting,
  onCancel,
  onApprove,
}: {
  request: AccessRequest | null;
  submitting: boolean;
  onCancel: () => void;
  onApprove: (body: ApproveAccessRequestBody) => void;
}): React.ReactElement {
  // Keyed on the request id from the parent, so each open starts from defaults.
  const [workspaceName, setWorkspaceName] = useState(request ? defaultWorkspaceName(request) : '');
  const [grantDemo, setGrantDemo] = useState(true);
  const [platformAdmin, setPlatformAdmin] = useState(false);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onApprove({
      workspace_name: workspaceName.trim() || undefined,
      grant_demo_workspace: grantDemo,
      platform_admin: platformAdmin,
    });
  };

  return (
    <Dialog
      open={request !== null}
      onOpenChange={(open) => {
        if (!open && !submitting) onCancel();
      }}
    >
      <DialogContent>
        <form onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Approve {request?.display_name}</DialogTitle>
            <DialogDescription>
              Creates an account for {request?.email}, a workspace they administer, and an invite
              link to set their password.
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-4 py-4">
            <div className="flex flex-col gap-2">
              <Label htmlFor="approve-workspace-name">Workspace name</Label>
              <Input
                id="approve-workspace-name"
                value={workspaceName}
                maxLength={255}
                onChange={(event) => setWorkspaceName(event.target.value)}
                disabled={submitting}
              />
            </div>
            <div className="flex items-start gap-2">
              <Checkbox
                id="approve-grant-demo"
                checked={grantDemo}
                onCheckedChange={(value) => setGrantDemo(value === true)}
                disabled={submitting}
              />
              <Label htmlFor="approve-grant-demo" className="leading-tight">
                Add to Demo Lab workspace
                <span className="text-muted-foreground block text-xs font-normal">
                  Scientist access to the seeded demo runs, so there is data to look at on day one.
                </span>
              </Label>
            </div>
            <div className="flex items-start gap-2">
              <Checkbox
                id="approve-platform-admin"
                checked={platformAdmin}
                onCheckedChange={(value) => setPlatformAdmin(value === true)}
                disabled={submitting}
              />
              <Label htmlFor="approve-platform-admin" className="leading-tight">
                Also grant platform admin
                <span className="text-muted-foreground block text-xs font-normal">
                  Lets them see every account and approve requests. Leave off for testers.
                </span>
              </Label>
            </div>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onCancel} disabled={submitting}>
              Cancel
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? 'Approving…' : 'Approve and create account'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
