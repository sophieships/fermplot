'use client';

import { IconCheck, IconCopy } from '@tabler/icons-react';
import { useState } from 'react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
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
import type { DelegatedCredentialCreated } from '@/lib/validation/delegated-credentials.schema';

/**
 * The one place a secret is ever visible. It arrives in the create response, lives in this
 * component's props for as long as the dialog is open, and is never written to the query
 * cache or to storage; closing the dialog is the only way out and it cannot be reopened.
 */
export function CredentialSecretDialog({
  minted,
  onClose,
}: {
  minted: DelegatedCredentialCreated | null;
  onClose: () => void;
}): React.ReactElement {
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);
  const secret = minted?.secret ?? null;

  async function copy() {
    if (!secret) return;
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
      setCopyFailed(false);
    } catch {
      setCopied(false);
      setCopyFailed(true);
    }
  }

  return (
    <Dialog
      open={minted !== null}
      onOpenChange={(open) => {
        if (open) return;
        setCopied(false);
        onClose();
      }}
    >
      <DialogContent onInteractOutside={(event) => event.preventDefault()}>
        <DialogHeader>
          <DialogTitle>{minted?.credential.name} is ready</DialogTitle>
          <DialogDescription>
            Fingerprint {minted?.credential.fingerprint}. The fingerprint is all fermPlot keeps;
            the secret itself is stored only as a hash.
          </DialogDescription>
        </DialogHeader>
        {secret ? (
          <>
            <Alert variant="warning">
              <AlertTitle>You will not see this again</AlertTitle>
              <AlertDescription>
                Copy it into the agent&apos;s configuration now. Closing this dialog discards it,
                and there is no way to read it back — a lost secret is recovered by revoking this
                credential and minting another.
              </AlertDescription>
            </Alert>
            <div className="flex flex-col gap-2">
              <Label htmlFor="credential-secret">Secret</Label>
              <div className="flex gap-2">
                <Input
                  id="credential-secret"
                  readOnly
                  className="font-mono"
                  value={secret}
                  onFocus={(event) => event.currentTarget.select()}
                />
                <Button type="button" variant="outline" onClick={() => void copy()}>
                  {copied ? <IconCheck /> : <IconCopy />}
                  {copied ? 'Copied' : 'Copy'}
                </Button>
              </div>
              {copyFailed && (
                <p role="alert">Copy failed — select the field and copy it by hand.</p>
              )}
            </div>
          </>
        ) : (
          <Alert variant="error">
            <AlertTitle>This request had already been answered</AlertTitle>
            <AlertDescription>
              The credential exists, but its secret was returned to the earlier attempt and cannot
              be shown again. Revoke it and mint another.
            </AlertDescription>
          </Alert>
        )}
        <DialogFooter>
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
