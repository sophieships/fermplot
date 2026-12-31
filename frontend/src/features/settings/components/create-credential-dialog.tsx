import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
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
import { runsAPI } from '@/lib/api/endpoints/runs';
import {
  DEFAULT_TTL_DAYS,
  DELEGATED_RESOURCE_MODES,
  DELEGATED_ROLE_CEILINGS,
  DELEGATED_SCOPES,
  type DelegatedCredentialCreate,
  DelegatedCredentialCreateSchema,
  type DelegatedResourceMode,
  type DelegatedRoleCeiling,
  type DelegatedScope,
  FIXED_RUN_MAX,
  MAXIMUM_TTL_DAYS,
} from '@/lib/validation/delegated-credentials.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { RESOURCE_MODE_LABELS, SCOPE_LABELS } from '../lib/credential-labels';

const CEILING_LABELS: Record<DelegatedRoleCeiling, string> = {
  viewer: 'Viewer',
  technician: 'Technician',
  scientist: 'Scientist',
};

export function CreateCredentialDialog({
  open,
  busy,
  error,
  workspaceName,
  onOpenChange,
  onSubmit,
}: {
  open: boolean;
  busy: boolean;
  error: string | null;
  workspaceName: string;
  onOpenChange: (open: boolean) => void;
  onSubmit: (body: DelegatedCredentialCreate) => void;
}): React.ReactElement {
  const { principal, scopeKey, isSwitching } = useCurrentUser();
  const isWorkspaceAdmin = principal?.active_workspace?.role === 'admin';
  const selectableScopes = isWorkspaceAdmin
    ? DELEGATED_SCOPES
    : DELEGATED_SCOPES.filter((scope) => scope !== 'export:read');
  const [offset, setOffset] = useState(0);
  const [watch, setWatch] = useState(false);
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState<DelegatedScope[]>(['data:read']);
  const [ceiling, setCeiling] = useState<DelegatedRoleCeiling>('viewer');
  const [mode, setMode] = useState<DelegatedResourceMode>('workspace');
  const [runIds, setRunIds] = useState<string[]>([]);
  const [days, setDays] = useState(String(DEFAULT_TTL_DAYS));
  const [invalid, setInvalid] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ['agent-credential-runs', scopeKey, offset],
    queryFn: ({ signal }) => runsAPI.list({ limit: 50, offset }, { signal }),
    enabled: open && !watch && mode === 'runs' && !isSwitching,
    retry: false,
  });

  function toggle<T>(values: T[], value: T): T[] {
    return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
  }

  function submit() {
    const parsed = DelegatedCredentialCreateSchema.safeParse({
      name: name.trim(),
      scopes: watch ? ['files:stage'] : scopes,
      role_ceiling: watch ? 'technician' : ceiling,
      resource_mode: watch ? 'workspace' : mode,
      run_ids: !watch && mode === 'runs' ? runIds : [],
      expires_in_days: Number(days),
    });
    if (!parsed.success) {
      setInvalid(parsed.error.issues[0].message);
      return;
    }
    setInvalid(null);
    onSubmit(parsed.data);
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>New agent credential</DialogTitle>
          <DialogDescription>
            The ceiling is fixed now and never widens. It is also capped by your live membership of{' '}
            {workspaceName}, so losing a role here lowers the credential too.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <fieldset className="space-y-4" disabled={busy}>
            <div className="space-y-1">
              <Label htmlFor="credential-name">Name</Label>
              <Input
                id="credential-name"
                required
                maxLength={120}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </div>

            <div className="flex items-center gap-2">
              <Checkbox
                id="folder-upload"
                checked={watch}
                onCheckedChange={(value) => setWatch(value === true)}
              />
              <Label htmlFor="folder-upload">Folder upload only</Label>
            </div>
            {!watch && (
              <>
                <fieldset className="space-y-2">
                  <legend className="text-sm font-medium">Scopes</legend>
                  {selectableScopes.map((scope) => (
                    <div key={scope} className="flex items-center gap-2 text-sm">
                      <Checkbox
                        id={`credential-scope-${scope}`}
                        checked={scopes.includes(scope)}
                        onCheckedChange={() => setScopes((current) => toggle(current, scope))}
                      />
                      <Label htmlFor={`credential-scope-${scope}`}>{SCOPE_LABELS[scope]}</Label>
                      <span className="text-muted-foreground font-mono text-xs">{scope}</span>
                    </div>
                  ))}
                </fieldset>

                <div className="space-y-1">
                  <Label htmlFor="credential-ceiling">Role ceiling</Label>
                  <select
                    id="credential-ceiling"
                    className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
                    value={ceiling}
                    onChange={(event) => setCeiling(event.target.value as DelegatedRoleCeiling)}
                  >
                    {DELEGATED_ROLE_CEILINGS.map((value) => (
                      <option key={value} value={value}>
                        {CEILING_LABELS[value]}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1">
                  <Label htmlFor="credential-mode">Reach</Label>
                  <select
                    id="credential-mode"
                    className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
                    value={mode}
                    onChange={(event) => {
                      setMode(event.target.value as DelegatedResourceMode);
                      setRunIds([]);
                    }}
                  >
                    {DELEGATED_RESOURCE_MODES.map((value) => (
                      <option key={value} value={value}>
                        {RESOURCE_MODE_LABELS[value]}
                      </option>
                    ))}
                  </select>
                  <p className="text-muted-foreground text-xs">
                    {mode === 'workspace'
                      ? 'Covers the workspace, including runs created later.'
                      : `Fixes 1 to ${FIXED_RUN_MAX} runs. The list never grows later.`}
                  </p>
                </div>

                {mode === 'runs' && (
                  <fieldset className="max-h-56 space-y-2 overflow-y-auto rounded-md border p-3">
                    <legend className="text-sm font-medium">
                      Runs ({runIds.length} of {FIXED_RUN_MAX})
                    </legend>
                    {!isSwitching && runs.data?.runs.length ? (
                      runs.data.runs.map((run) => (
                        <div key={run.id} className="flex items-center gap-2 text-sm">
                          <Checkbox
                            id={`credential-run-${run.id}`}
                            checked={runIds.includes(run.id)}
                            disabled={!runIds.includes(run.id) && runIds.length >= FIXED_RUN_MAX}
                            onCheckedChange={() => setRunIds((current) => toggle(current, run.id))}
                          />
                          <Label htmlFor={`credential-run-${run.id}`} className="min-w-0">
                            <span className="truncate">{run.name}</span>
                          </Label>
                        </div>
                      ))
                    ) : runs.isError && !isSwitching ? (
                      <LoadError error={runs.error} onRetry={() => void runs.refetch()} />
                    ) : (
                      <p role="status" className="text-muted-foreground text-sm">
                        {isSwitching || runs.isPending
                          ? 'Loading runs…'
                          : offset === 0
                            ? 'This workspace holds no runs yet.'
                            : 'No runs on this page.'}
                      </p>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        disabled={offset === 0 || runs.isFetching || isSwitching}
                        onClick={() => setOffset(offset - 50)}
                      >
                        Previous runs
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        disabled={
                          !runs.data ||
                          offset + 50 >= runs.data.total ||
                          runs.isFetching ||
                          isSwitching
                        }
                        onClick={() => setOffset(offset + 50)}
                      >
                        Next runs
                      </Button>
                      {!isSwitching && runs.data && (
                        <span className="text-sm">
                          Page {offset / 50 + 1} of {Math.max(1, Math.ceil(runs.data.total / 50))}
                        </span>
                      )}
                    </div>
                  </fieldset>
                )}
              </>
            )}
            <div className="space-y-1">
              <Label htmlFor="credential-days">Expires in (days)</Label>
              <Input
                id="credential-days"
                type="number"
                min={1}
                max={MAXIMUM_TTL_DAYS}
                value={days}
                onChange={(event) => setDays(event.target.value)}
              />
              <p className="text-muted-foreground text-xs">At most {MAXIMUM_TTL_DAYS} days.</p>
            </div>
          </fieldset>

          {(invalid ?? error) && (
            <Alert variant="error">
              <AlertDescription>{invalid ?? error}</AlertDescription>
            </Alert>
          )}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? 'Minting…' : 'Mint credential'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
