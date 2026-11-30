'use client';

import { useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type {
  DelegatedCredentialCreated,
  DelegatedCredentialSummary,
} from '@/lib/api/endpoints/api-tokens';
import { countLabel } from '@/lib/count-label';
import { canManageAgentCredentials } from '@/lib/credential-management';
import { formatTimestamp } from '@/lib/format-timestamp';
import {
  type DelegatedCredentialCreate,
  MAXIMUM_ACTIVE_CREDENTIALS,
} from '@/lib/validation/delegated-credentials.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { CreateCredentialDialog } from './components/create-credential-dialog';
import { CredentialSecretDialog } from './components/credential-secret-dialog';
import {
  credentialError,
  MANAGEMENT_ROLE_REQUIRED,
  useAgentCredentials,
  useCredentialCommands,
} from './hooks/use-agent-credentials';
import { RESOURCE_MODE_LABELS, SCOPE_LABELS } from './lib/credential-labels';

function when(iso: string | null): string {
  return formatTimestamp(iso, iso ?? 'Never');
}

function StatusBadge({ credential }: { credential: DelegatedCredentialSummary }) {
  if (credential.status === 'revoked')
    return <Badge variant="outline">Revoked {when(credential.revoked_at)}</Badge>;
  if (credential.status === 'expired') return <Badge variant="outline">Expired</Badge>;
  if (credential.status === 'active') return <Badge variant="secondary">Active</Badge>;
  return <Badge variant="outline">Unknown status</Badge>;
}

export default function AgentCredentialsView(): React.ReactElement {
  const { principal, scopeKey } = useCurrentUser();
  const workspace = principal?.active_workspace;
  const manager = canManageAgentCredentials(workspace?.role);
  const list = useAgentCredentials(manager);
  const { create, revoke, forgetIdempotencyKey } = useCredentialCommands();
  const [creating, setCreating] = useState(false);
  const [minted, setMinted] = useState<DelegatedCredentialCreated | null>(null);
  const [revoking, setRevoking] = useState<DelegatedCredentialSummary | null>(null);

  const credentials = list.data?.credentials ?? [];
  // A status this client does not know may still hold one of the workspace's slots.
  const active = credentials.filter(
    (credential) => credential.status !== 'revoked' && credential.status !== 'expired'
  ).length;

  function mint(body: DelegatedCredentialCreate) {
    create.mutate(body, {
      onSuccess: (result) => {
        setCreating(false);
        setMinted(result);
      },
    });
  }

  return (
    <PageContainer className="flex flex-col gap-6">
      <PageHeader
        title="Agent credentials"
        actions={
          !manager ? null : (
            <Button
              variant="cta"
              disabled={active >= MAXIMUM_ACTIVE_CREDENTIALS}
              onClick={() => {
                create.reset();
                forgetIdempotencyKey();
                setCreating(true);
              }}
            >
              New credential
            </Button>
          )
        }
      />

      {!manager ? (
        <Alert variant="warning">
          <AlertDescription>{MANAGEMENT_ROLE_REQUIRED}</AlertDescription>
        </Alert>
      ) : (
        <>
          {active >= MAXIMUM_ACTIVE_CREDENTIALS && (
            <Alert variant="warning">
              <AlertDescription>
                You hold the maximum of {MAXIMUM_ACTIVE_CREDENTIALS} active credentials in this
                workspace. Revoke one before minting another.
              </AlertDescription>
            </Alert>
          )}
          {list.error && (
            <Alert variant="error">
              <AlertDescription>
                {credentialError(list.error, 'Your credentials could not be read.')}{' '}
                <Button variant="outline" size="sm" onClick={() => void list.refetch()}>
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          )}
          {revoke.error && (
            <Alert variant="error">
              <AlertDescription>
                {credentialError(revoke.error, 'That credential could not be revoked.')}
              </AlertDescription>
            </Alert>
          )}

          {list.isPending ? (
            <p role="status" className="text-muted-foreground text-sm">
              Loading credentials…
            </p>
          ) : credentials.length === 0 ? (
            <p role="status" className="text-muted-foreground text-sm">
              No agent credential has been minted for you in this workspace.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Fingerprint</TableHead>
                  <TableHead>Reach</TableHead>
                  <TableHead>Scopes</TableHead>
                  <TableHead>Expires</TableHead>
                  <TableHead>Last used</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {credentials.map((credential) => (
                  <TableRow key={credential.id}>
                    <TableCell className="font-medium">{credential.name}</TableCell>
                    <TableCell className="font-mono text-xs">{credential.fingerprint}</TableCell>
                    <TableCell>
                      {Object.hasOwn(RESOURCE_MODE_LABELS, credential.resource_mode)
                        ? RESOURCE_MODE_LABELS[credential.resource_mode]
                        : 'Unknown reach'}
                      {credential.resource_mode === 'runs' && (
                        <span className="text-muted-foreground block text-xs">
                          {countLabel(credential.run_ids.length, 'run')}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-xs">
                      {credential.scopes
                        .map((scope) =>
                          Object.hasOwn(SCOPE_LABELS, scope) ? SCOPE_LABELS[scope] : 'Unknown scope'
                        )
                        .join(', ')}
                    </TableCell>
                    <TableCell className="text-xs">{when(credential.expires_at)}</TableCell>
                    <TableCell className="text-xs">{when(credential.last_used_at)}</TableCell>
                    <TableCell>
                      <StatusBadge credential={credential} />
                    </TableCell>
                    <TableCell>
                      {credential.status === 'active' && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={revoke.isPending}
                          aria-label={`Revoke ${credential.name}`}
                          onClick={() => setRevoking(credential)}
                        >
                          Revoke
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}

      {creating && (
        <CreateCredentialDialog
          key={scopeKey}
          open={creating}
          busy={create.isPending}
          error={
            create.error ? credentialError(create.error, 'The credential was not minted.') : null
          }
          workspaceName={workspace?.name ?? 'this workspace'}
          onOpenChange={setCreating}
          onSubmit={mint}
        />
      )}
      {minted && (
        <CredentialSecretDialog
          minted={minted}
          onClose={() => {
            setMinted(null);
            create.reset();
          }}
        />
      )}

      <AlertDialog open={revoking !== null} onOpenChange={(open) => !open && setRevoking(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke {revoking?.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              Revocation is immediate and cannot be undone. Requests already authorized finish;
              every later one is refused.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (revoking) revoke.mutate(revoking.id);
                setRevoking(null);
              }}
            >
              Revoke
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </PageContainer>
  );
}
