'use client';

import { useNavigate } from '@tanstack/react-router';
import { useCallback, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { ExperimentActionReceipt } from '@/lib/api/endpoints/experiment-actions';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal } from '@/lib/api/errors';
import { humanizeCode } from '@/lib/status';
import {
  type ExperimentDuplicate,
  ExperimentDuplicateSchema,
} from '@/lib/validation/experiment-actions.schema';
import { SampleRoleSchema } from '@/lib/validation/experiment-design.schema';
import { ExperimentTypeSchema, isKnownExperimentStatus } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useExperimentAction } from '../hooks/use-experiment-action';
import { useStudyUnitSelection } from '../hooks/use-study-unit-selection';
import { designSelectClass, hasKnownSampleRole, plannedUnitLabel } from '../lib/design-utils';
import { DesignPageNav, DesignUnavailable } from './design-controls';
import {
  ExperimentActionFeedback,
  ExperimentWriteAvailability,
} from './experiment-action-feedback';
import { ExperimentReferencePicker } from './experiment-reference-picker';
import { StudyUnitSelection } from './study-unit-selection';

function DuplicateSession({ experiment }: { experiment: ExperimentDetail }) {
  const navigate = useNavigate();
  const capabilities = useSessionCapabilities();
  const sourceKnown = isKnownExperimentStatus(experiment.status);
  const allowed = sourceKnown && capabilities.can('experiments.duplicate');
  const [open, setOpen] = useState(false),
    [denied, setDenied] = useState(false);
  const [name, setName] = useState(''),
    [type, setType] = useState<string>(
      ExperimentTypeSchema.safeParse(experiment.experiment_type).data ?? ''
    );
  const [selection, setSelection] = useState<'all' | 'selected'>('all'),
    [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [roles, setRoles] = useState<Record<string, string>>({}),
    [roleOffset, setRoleOffset] = useState(0);
  const [copyReferences, setCopyReferences] = useState(false),
    [ownerId, setOwnerId] = useState<string | null>(null),
    [ownerLabel, setOwnerLabel] = useState('');
  const revoke = useCallback(() => {
    setDenied(true);
    setOpen(false);
    setSelectedIds([]);
    setRoles({});
  }, []);
  const command = useExperimentAction<ExperimentDuplicate>({
    allowed,
    write: (body, key, revisions, signal) =>
      experimentActionsAPI.duplicate(experiment.id, body, key, revisions[experiment.id], {
        signal,
      }),
    onDenied: revoke,
  });
  const latest = command.latest?.find((row) => row.id === experiment.id);
  const units = useStudyUnitSelection(
    experiment.id,
    selection === 'all' ? null : selectedIds,
    latest?.record_revision ?? experiment.record_revision,
    open
  );
  const unclassified = units.data?.data.filter((unit) => unit.sample_role === 'unclassified') ?? [];
  const unsupportedUnit = units.data?.data.find((unit) => !hasKnownSampleRole(unit));
  function dismiss() {
    setOpen(false);
    if (!command.pending) {
      command.reset();
      setName('');
      setSelectedIds([]);
      setRoles({});
      setCopyReferences(false);
      setOwnerId(null);
      setOwnerLabel('');
      setSelection('all');
      setRoleOffset(0);
    }
  }
  async function save() {
    if (!allowed || unsupportedUnit || (latest && !isKnownExperimentStatus(latest.status))) return;
    if (command.pending) {
      openCreated(await command.submit(command.pending.body, command.pending.revisions));
      return;
    }
    if (!units.data || units.error) return;
    const missing = unclassified.find((unit) => !roles[unit.id]);
    if (missing) {
      command.localError(`Choose a sample role for ${plannedUnitLabel(missing)}.`);
      return;
    }
    const parsed = ExperimentDuplicateSchema.safeParse({
      name,
      experiment_type: type || null,
      unit_ids: selection === 'all' ? null : selectedIds,
      sample_role_overrides: Object.fromEntries(
        unclassified.map((unit) => [unit.id, roles[unit.id]])
      ),
      copy_references: copyReferences,
      owner_membership_id: ownerId,
    });
    if (!type) {
      command.localError('Choose an experiment type.');
      return;
    }
    if (!parsed.success) {
      command.localError(parsed.error.issues[0].message);
      return;
    }
    openCreated(await command.submit(parsed.data, { [experiment.id]: experiment.record_revision }));
  }
  function openCreated(receipt: ExperimentActionReceipt | null) {
    if (receipt?.result.kind !== 'experiment') return;
    dismiss();
    void navigate({ to: '/experiments/$id', params: { id: receipt.result.id } });
  }
  if (denied || isAccessRefusal(units.error)) return <DesignUnavailable />;
  return (
    <>
      {!sourceKnown && (
        <p className="text-muted-foreground text-sm">
          Unknown experiment status. Follow-up creation is unavailable.
        </p>
      )}
      <Button
        variant="outline"
        size="sm"
        disabled={!sourceKnown || (!allowed && !command.pending)}
        onClick={() => setOpen(true)}
      >
        {command.pending ? 'Recover follow-up creation' : 'Create follow-up'}
      </Button>
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
        <DialogContent
          className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl"
          onInteractOutside={(event) => event.preventDefault()}
        >
          <DialogHeader>
            <DialogTitle>Create planned follow-up</DialogTitle>
            <DialogDescription data-testid="follow-up-scope">
              The selected planned units, their placements, factors and planned conditions are
              copied under new ids into a new experiment linked to this predecessor. Executions,
              recorded conditions, observations, response definitions, completion history and
              conclusions are not copied: they stay with the source.
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <ExperimentWriteAvailability
              reason={allowed ? null : capabilities.writeUnavailableReason}
              onRetry={() => void capabilities.refresh()}
            />
            <fieldset disabled={command.busy || Boolean(command.pending)} className="space-y-4">
              <div className="space-y-1">
                <Label htmlFor="follow-up-name">Follow-up name</Label>
                <Input
                  id="follow-up-name"
                  required
                  maxLength={255}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="follow-up-type">Experiment type</Label>
                <select
                  id="follow-up-type"
                  className={designSelectClass}
                  required
                  value={type}
                  onChange={(event) => setType(event.target.value)}
                >
                  <option value="" disabled>
                    Choose an experiment type
                  </option>
                  {ExperimentTypeSchema.options.map((value) => (
                    <option key={value} value={value}>
                      {humanizeCode(value)}
                    </option>
                  ))}
                </select>
              </div>
              <fieldset className="space-y-2">
                <legend className="mb-2 text-sm font-medium">Planned units to copy</legend>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name="follow-up-selection"
                    checked={selection === 'all'}
                    onChange={() => {
                      setSelection('all');
                      setRoleOffset(0);
                    }}
                  />
                  All active planned units ({experiment.planned_unit_count})
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name="follow-up-selection"
                    checked={selection === 'selected'}
                    onChange={() => {
                      setSelection('selected');
                      setRoleOffset(0);
                    }}
                  />
                  Choose units explicitly
                </label>
              </fieldset>
              {selection === 'selected' && (
                <StudyUnitSelection
                  experimentId={experiment.id}
                  selectedIds={selectedIds}
                  limit={500}
                  disabled={command.busy || Boolean(command.pending)}
                  onChange={setSelectedIds}
                  onDenied={revoke}
                />
              )}
              {units.error ? (
                <div role="alert" className="space-y-2 text-sm">
                  <p>
                    Could not verify selected units. A follow-up can copy at most 500 active units;
                    larger experiments need an explicit selection.
                  </p>
                  <Button type="button" variant="outline" onClick={() => void units.refetch()}>
                    Reload selected units
                  </Button>
                </div>
              ) : units.isFetching ? (
                <p role="status" className="text-sm">
                  Checking the selected design…
                </p>
              ) : (
                units.data && (
                  <p className="text-muted-foreground text-xs">
                    {units.data.data.length} active planned units selected for the follow-up.
                  </p>
                )
              )}
              {unsupportedUnit && (
                <p role="status" className="text-muted-foreground text-sm">
                  {plannedUnitLabel(unsupportedUnit)} has an unknown sample role.
                </p>
              )}
              {unclassified.length > 0 && (
                <section aria-label="Classify copied units" className="space-y-3">
                  <h3 className="text-sm font-medium">Classify unclassified source units</h3>
                  <p className="text-muted-foreground text-xs">
                    The source classification remains unchanged.
                  </p>
                  {unclassified.slice(roleOffset, roleOffset + 20).map((unit) => (
                    <div key={unit.id} className="space-y-1">
                      <Label htmlFor={`copy-role-${unit.id}`}>{plannedUnitLabel(unit)}</Label>
                      <select
                        id={`copy-role-${unit.id}`}
                        className={designSelectClass}
                        value={roles[unit.id] ?? ''}
                        required
                        onChange={(event) =>
                          setRoles((current) => ({ ...current, [unit.id]: event.target.value }))
                        }
                      >
                        <option value="" disabled>
                          Choose a sample role
                        </option>
                        {SampleRoleSchema.options.map((role) => (
                          <option key={role} value={role}>
                            {humanizeCode(role)}
                          </option>
                        ))}
                      </select>
                    </div>
                  ))}
                  <DesignPageNav
                    offset={roleOffset}
                    total={unclassified.length}
                    disabled={command.busy}
                    label="Copied unit classification pages"
                    onChange={setRoleOffset}
                  />
                </section>
              )}
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-1 accent-primary"
                  checked={copyReferences}
                  onChange={(event) => setCopyReferences(event.target.checked)}
                />
                <span>Also copy active labeled references</span>
              </label>
              <div className="space-y-2">
                <p className="text-sm font-medium">Follow-up owner</p>
                <ExperimentReferencePicker
                  kind="owner"
                  value={ownerId}
                  label={ownerLabel}
                  onChange={(id, label) => {
                    setOwnerId(id);
                    setOwnerLabel(label);
                  }}
                />
              </div>
            </fieldset>
            <ExperimentActionFeedback
              command={command}
              parentIds={[experiment.id]}
              canAccept={
                allowed &&
                Boolean(
                  latest &&
                    units.data?.etag ===
                      experimentEtag({
                        id: experiment.id,
                        record_revision: latest.record_revision,
                      }) &&
                    !units.error &&
                    !unsupportedUnit
                )
              }
            >
              <p className="text-sm">
                Review the refreshed unit selection and role classifications above before creating
                the follow-up.
              </p>
            </ExperimentActionFeedback>
            <div className="flex flex-wrap justify-end gap-2 border-t pt-4">
              <Button type="button" variant="outline" onClick={dismiss}>
                {command.pending ? 'Close and recover later' : 'Cancel'}
              </Button>
              <Button
                type="submit"
                disabled={
                  !allowed ||
                  command.busy ||
                  command.conflict ||
                  command.terminal ||
                  Boolean(unsupportedUnit) ||
                  Boolean(latest && !isKnownExperimentStatus(latest.status)) ||
                  (!command.pending && (!units.data || Boolean(units.error) || units.isFetching))
                }
              >
                {command.busy
                  ? 'Creating…'
                  : command.pending
                    ? 'Retry saved request'
                    : 'Create planned follow-up'}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
export function ExperimentDuplicate({ experiment }: { experiment: ExperimentDetail }) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  if (isSwitching || !capabilities.retains('experiments.duplicate')) return null;
  return (
    <DuplicateSession
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}`}
      experiment={experiment}
    />
  );
}
