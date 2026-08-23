'use client';

import { IconCheck, IconCopy } from '@tabler/icons-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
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

export interface IssuedInvite {
  email: string;
  inviteUrl: string;
  expiresAt: string;
}

function formatExpiry(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/**
 * Shows an invite link the admin can forward by hand.
 *
 * Always shown, even though the server also emails the link: while the mail
 * sender is in the SES sandbox the requester's copy may never arrive, and a
 * token that only ever lived in an email nobody received would strand the
 * approval.
 */
export function InviteLinkDialog({
  invite,
  onClose,
}: {
  invite: IssuedInvite | null;
  onClose: () => void;
}): React.ReactElement {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    if (!invite) return;
    try {
      await navigator.clipboard.writeText(invite.inviteUrl);
      setCopied(true);
    } catch {
      // Clipboard access can be refused; the field is selectable by hand.
      setCopied(false);
    }
  };

  return (
    <Dialog
      open={invite !== null}
      onOpenChange={(open) => {
        if (!open) {
          setCopied(false);
          onClose();
        }
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Invite link for {invite?.email}</DialogTitle>
          <DialogDescription>
            An invite email was sent if mail is configured; forward this link if it doesn&apos;t
            arrive. It can be used once and expires {invite ? formatExpiry(invite.expiresAt) : ''}.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          <Label htmlFor="invite-link">Invite link</Label>
          <div className="flex gap-2">
            <Input
              id="invite-link"
              readOnly
              value={invite?.inviteUrl ?? ''}
              onFocus={(event) => event.currentTarget.select()}
            />
            <Button type="button" variant="outline" onClick={() => void copy()}>
              {copied ? <IconCheck /> : <IconCopy />}
              {copied ? 'Copied' : 'Copy'}
            </Button>
          </div>
        </div>
        <DialogFooter>
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
