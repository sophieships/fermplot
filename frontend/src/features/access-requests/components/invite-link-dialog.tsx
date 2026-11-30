'use client';

import { IconCheck, IconCopy } from '@tabler/icons-react';
import { useState } from 'react';
import { toast } from 'sonner';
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
import { logError } from '@/lib/error-utils';
import { formatTimestamp } from '@/lib/format-timestamp';

export interface IssuedInvite {
  email: string;
  inviteUrl: string;
  expiresAt: string;
}

/** Always shown even though the server emails the link: in the SES sandbox the email may never arrive. */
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
    } catch (error) {
      logError(error);
      setCopied(false);
      toast.error('The invite link could not be copied. Copy it from the field instead.');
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
            arrive. It can be used once and expires{' '}
            {invite ? formatTimestamp(invite.expiresAt, invite.expiresAt) : ''}.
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
