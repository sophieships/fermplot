import { IconArrowRight, IconChevronDown, IconGitBranch } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { toast } from 'sonner';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { OptionSelect } from '@/components/option-select';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type RunReceipt, runsAPI } from '@/lib/api/endpoints/runs';
import { type ChangeReason, toRequiredChangeReasonPayload } from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatTimestamp } from '@/lib/format-timestamp';
import { runKeys } from '@/lib/run-query-keys';
import { textareaClass } from '@/lib/textarea-class';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal } from '../lib/run-write';
import {
  connectedTransfers,
  pastedTransfers,
  type SeedLink,
  type Train,
  type Transfer,
} from '../lib/seed-train';

export function SeedTrain({ runId }: { runId: string }) {
  const [open, setOpen] = useState(false);
  const { scopeKey, principal } = useCurrentUser();
  const query = useQuery({
    queryKey: runKeys.seedTrain(scopeKey),
    queryFn: runsAPI.seedTrain,
    enabled: open,
    staleTime: 0,
  });
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <h2>
        <CollapsibleTrigger asChild>
          <Button size="sm" variant="outline">
            <IconGitBranch aria-hidden />
            Seed train
            <IconChevronDown aria-hidden className={open ? 'rotate-180' : ''} />
          </Button>
        </CollapsibleTrigger>
      </h2>
      <CollapsibleContent className="mt-2 space-y-3 rounded-lg border p-3 text-sm">
        {query.error ? (
          <LoadError error={getApiErrorMessage(query.error)} onRetry={() => void query.refetch()} />
        ) : query.data ? (
          <Transfers
            train={query.data}
            runId={runId}
            editable={permitsWorkspaceWrite(principal?.active_workspace?.role, 'scientist')}
          />
        ) : (
          'Loading seed train…'
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

type Mode = 'source' | 'recipient' | 'bank' | 'paste' | SeedLink;

function Transfers({ train, runId, editable }: { train: Train; runId: string; editable: boolean }) {
  const [mode, setMode] = useState<Mode | null>(null);
  const runs = new Map(train.runs.map((run) => [run.id, run]));
  const names = new Set<string>();
  const duplicateNames = new Set<string>();
  for (const run of train.runs) {
    if (names.has(run.name)) duplicateNames.add(run.name);
    names.add(run.name);
  }
  const links = connectedTransfers(train.links, runId);
  const archived = (id: string) => runs.get(id)?.status === 'archived';
  function node(id: string) {
    const run = runs.get(id);
    const label = [
      run?.name ?? id,
      run && duplicateNames.has(run.name) && id.slice(0, 8),
      run?.strain,
      archived(id) && 'Archived',
    ]
      .filter(Boolean)
      .join(' · ');
    return id === runId ? (
      <strong className="rounded bg-accent px-2 py-1">{label}</strong>
    ) : (
      <Link className="text-primary underline underline-offset-4" to="/runs/$id" params={{ id }}>
        {label}
      </Link>
    );
  }
  return (
    <>
      {links.length === 0 && <span className="text-muted-foreground">No seed links</span>}
      <ul className="max-h-72 divide-y overflow-auto">
        {links.map((link) => (
          <li key={link.id} className="grid items-center gap-2 py-2 lg:grid-cols-[3fr_2fr]">
            <div className="grid min-w-0 flex-1 grid-cols-[1fr_auto_1fr] items-center gap-3 wrap-anywhere">
              <div className="text-right">
                {link.source_run_id
                  ? node(link.source_run_id)
                  : [
                      link.bank,
                      link.lot && 'Lot ' + link.lot,
                      link.passage != null && 'Passage ' + link.passage,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
              </div>
              <IconArrowRight className="size-4 text-muted-foreground" aria-label="seeded" />
              <div>{node(link.run_id)}</div>
            </div>
            <div className="flex w-full items-center justify-end gap-2 text-xs text-muted-foreground lg:w-auto">
              {link.volume_ml != null && <span>{link.volume_ml} mL</span>}
              {link.transferred_at && (
                <time dateTime={link.transferred_at}>{formatTimestamp(link.transferred_at)}</time>
              )}
              {editable &&
                !mode &&
                (link.run_id === runId || link.source_run_id === runId) &&
                !archived(link.run_id) &&
                !(link.source_run_id && archived(link.source_run_id)) && (
                  <Button variant="ghost" size="xs" onClick={() => setMode(link)}>
                    Unlink
                  </Button>
                )}
            </div>
          </li>
        ))}
      </ul>
      {mode ? (
        <TransferForm mode={mode} runId={runId} train={train} onClose={() => setMode(null)} />
      ) : (
        editable &&
        !archived(runId) && (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => setMode('source')}>
              Add source run
            </Button>
            <Button variant="outline" size="sm" onClick={() => setMode('recipient')}>
              Add recipient run
            </Button>
            <Button variant="outline" size="sm" onClick={() => setMode('bank')}>
              Add vial or bank
            </Button>
            <Button variant="outline" size="sm" onClick={() => setMode('paste')}>
              Paste links
            </Button>
          </div>
        )
      )}
    </>
  );
}

function TransferForm({
  mode,
  runId,
  train,
  onClose,
}: {
  mode: Mode;
  runId: string;
  train: Train;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [other, setOther] = useState('');
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const change = toRequiredChangeReasonPayload({ change_reason: reason, change_reason_note: note });
  const command = useReceiptCommand<RunReceipt>({
    invalidate: [runKeys.seedTrain(scopeKey), ['run-facets', scopeKey]],
    refusal: commandRefusal('Editing seed links requires the scientist role.'),
  });
  const removing = typeof mode !== 'string';
  const chooseRun = mode === 'source' || mode === 'recipient';

  async function save(form: FormData) {
    if (!change) return;
    const value = (name: string) => String(form.get(name) ?? '').trim();
    const time = value('time');
    if (value('volume') && Number(value('volume')) <= 0) {
      setError('Enter a positive volume in mL or leave it blank.');
      return;
    }
    let add: Transfer[] = [];
    if (mode === 'paste') {
      const parsed = pastedTransfers(String(form.get('links') ?? ''), train.runs);
      if (typeof parsed === 'string') {
        setError(parsed);
        return;
      }
      add = parsed;
    } else if (!removing) {
      add = [
        {
          run_id: mode === 'recipient' ? other : runId,
          source_run_id: mode === 'recipient' ? runId : other || null,
          bank: value('bank') || null,
          lot: value('lot') || null,
          passage: value('passage') ? Number(value('passage')) : null,
          transferred_at: time ? time + 'Z' : null,
          volume_ml: value('volume') ? Number(value('volume')) : null,
        },
      ];
    }
    const body = removing ? { ...change, remove: mode.id } : { ...change, add };
    const target = mode === 'paste' ? add[0].run_id : runId;
    setError('');
    const receipt = await command.run(
      commandSignature('run.seed_links.edit', [target, body]),
      (key) => runsAPI.editSeedLinks(target, body, key)
    );
    if (receipt) {
      toast.success(
        removing
          ? 'Seed link removed.'
          : add.length === 1
            ? 'Seed link saved.'
            : add.length + ' seed links saved.'
      );
      onClose();
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void save(new FormData(event.currentTarget));
      }}
    >
      <fieldset disabled={command.busy} className="min-w-0 space-y-3">
        {removing ? (
          <legend className="font-medium">
            Unlink {train.runs.find((run) => run.id === mode.source_run_id)?.name ?? mode.bank} →{' '}
            {train.runs.find((run) => run.id === mode.run_id)?.name}?
          </legend>
        ) : mode === 'paste' ? (
          <label className="block">
            Paste up to 200 rows without headers. Use tab-separated source and recipient run names
            or IDs, then optional mL and time with UTC offset.
            <textarea
              className={textareaClass}
              name="links"
              required
              placeholder={'Seed A\tRun 1\t50\t2026-12-10T15:30Z'}
            />
          </label>
        ) : (
          <div className="grid gap-3 sm:grid-cols-3">
            {chooseRun ? (
              <label>
                {mode === 'source' ? 'Source run' : 'Recipient run'}
                <OptionSelect
                  aria-label={mode === 'source' ? 'Source run' : 'Recipient run'}
                  value={other}
                  onChange={setOther}
                  placeholder="Choose run"
                  options={train.runs
                    .filter((run) => run.id !== runId && run.status !== 'archived')
                    .map((run) => ({
                      value: run.id,
                      label: run.name + ' · ' + run.id.slice(0, 8),
                    }))}
                />
              </label>
            ) : (
              <>
                <label>
                  Vial or cell bank
                  <Input name="bank" required maxLength={200} />
                </label>
                <label>
                  Lot
                  <Input name="lot" maxLength={200} />
                </label>
                <label>
                  Passage
                  <Input name="passage" type="number" min="0" max="2147483647" />
                </label>
              </>
            )}
            <label>
              Transfer volume (mL)
              <Input name="volume" type="number" min="0" step="any" />
            </label>
            <label>
              Transfer time (UTC)
              <Input name="time" type="datetime-local" step="1" />
            </label>
          </div>
        )}
        <ChangeReasonField
          required
          reason={reason}
          note={note}
          onReasonChange={setReason}
          onNoteChange={setNote}
        />
        {(error || command.error) && (
          <div role="alert" className="text-destructive">
            {error || command.error}
          </div>
        )}
        <div className="flex gap-2">
          <Button size="sm" type="submit" disabled={!change || (chooseRun && !other)}>
            {removing ? 'Remove link' : mode === 'paste' ? 'Save links' : 'Save link'}
          </Button>
          <Button size="sm" type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
        </div>
      </fieldset>
    </form>
  );
}
