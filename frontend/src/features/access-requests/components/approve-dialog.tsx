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
import type { AccessRequest } from '@/lib/api/endpoints/access-requests';
import type { ApproveAccessRequestBody } from '@/lib/validation/access-request.schema';

export function defaultWorkspaceName(request: AccessRequest): string {
  return request.organization?.trim() || `${request.display_name}'s Lab`;
}

export function ApproveDialog({
  request,
  submitting,
  error,
  onCancel,
  onApprove,
}: {
  request: AccessRequest | null;
  submitting: boolean;
  error: string | null;
  onCancel: () => void;
  onApprove: (body: ApproveAccessRequestBody) => void;
}): React.ReactElement {
  // Keyed on the request id from the parent, so each request starts from defaults.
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
            <DialogDescription className="sr-only">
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
                Add to the example workspace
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
              </Label>
            </div>
            {error && (
              <p role="alert" className="text-destructive text-sm">
                {error}
              </p>
            )}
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
