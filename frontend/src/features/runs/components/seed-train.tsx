import { IconArrowRight, IconChevronDown, IconGitBranch } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useLayoutEffect, useRef, useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { PickerList } from '@/components/picker-list';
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
import { seedBankLabel } from '@/lib/run-utils';
import { textareaClass } from '@/lib/textarea-class';
import { toast } from '@/lib/toast';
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
  const opener = useRef<HTMLButtonElement | null>(null);
  const firstAction = useRef<HTMLButtonElement>(null);
  const open = (next: Mode) => (event: React.MouseEvent<HTMLButtonElement>) => {
    opener.current = event.currentTarget;
    setMode(next);
  };
  useLayoutEffect(() => {
    if (!mode && opener.current) {
      (opener.current.isConnected ? opener.current : firstAction.current)?.focus();
      opener.current = null;
    }
  }, [mode]);
  const runs = new Map(train.runs.map((run) => [run.id, run]));
  const names = new Set<string>();
  const duplicateNames = new Set<string>();
  for (const run of train.runs) {
    if (names.has(run.name)) duplicateNames.add(run.name);
    names.add(run.name);
  }
  const links = connectedTransfers(train.links, runId);
  const archived = (id: string) => runs.get(id)?.status === 'archived';
  function label(id: string) {
    const run = runs.get(id);
    return [
      run?.name ?? id,
      run && duplicateNames.has(run.name) && id.slice(0, 8),
      run?.strain,
      archived(id) && 'Archived',
    ]
      .filter(Boolean)
      .join(' · ');
  }
  function unlink(link: SeedLink) {
    const source = link.source_run_id ? label(link.source_run_id) : seedBankLabel(link);
    return (
      'Unlink ' +
      source +
      ' from ' +
      label(link.run_id) +
      (link.transferred_at ? ' at ' + link.transferred_at : '')
    );
  }
  function node(id: string) {
    return id === runId ? (
      <strong className="inline-block rounded bg-accent px-2 py-1">{label(id)}</strong>
    ) : (
      <Link className="text-primary underline underline-offset-4" to="/runs/$id" params={{ id }}>
        {label(id)}
      </Link>
    );
  }
  return (
    <>
      {links.length === 0 && <span className="text-muted-foreground">No seed links</span>}
      <ul className="max-h-96 divide-y overflow-auto">
        {links.map((link) => {
          const locked =
            archived(link.run_id) || Boolean(link.source_run_id && archived(link.source_run_id));
          return (
            <li key={link.id} className="grid items-center gap-2 py-2 lg:grid-cols-[3fr_2fr]">
              <div className="grid min-w-0 flex-1 grid-cols-[1fr_auto_1fr] items-center gap-3 wrap-anywhere">
                <div className="text-right">
                  {link.source_run_id ? node(link.source_run_id) : seedBankLabel(link)}
                </div>
                <IconArrowRight className="size-4 text-muted-foreground" aria-hidden />
                <span className="sr-only">seeded</span>
                <div>{node(link.run_id)}</div>
              </div>
              <div className="flex w-full flex-wrap items-center justify-end gap-2 text-xs text-muted-foreground lg:w-auto">
                {link.volume_ml != null && <span>{link.volume_ml} mL</span>}
                {link.transferred_at && (
                  <time dateTime={link.transferred_at}>{formatTimestamp(link.transferred_at)}</time>
                )}
                {editable && (link.run_id === runId || link.source_run_id === runId) && (
                  <>
                    {locked && (
                      <span id={link.id}>Restore archived runs to change their seed links.</span>
                    )}
                    <Button
                      variant="ghost"
                      size="xs"
                      disabled={locked || !!mode}
                      aria-describedby={locked ? link.id : undefined}
                      aria-label={unlink(link)}
                      onClick={open(link)}
                    >
                      Unlink
                    </Button>
                  </>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {editable && !archived(runId) && (
        <div className="flex flex-wrap gap-2" hidden={!!mode}>
          <Button ref={firstAction} variant="outline" size="sm" onClick={open('source')}>
            Add source run
          </Button>
          <Button variant="outline" size="sm" onClick={open('recipient')}>
            Add recipient run
          </Button>
          <Button variant="outline" size="sm" onClick={open('bank')}>
            Add vial or bank
          </Button>
          <Button variant="outline" size="sm" onClick={open('paste')}>
            Paste links
          </Button>
        </div>
      )}
      {mode && (
        <TransferForm
          mode={mode}
          runId={runId}
          train={train}
          confirmation={typeof mode === 'string' ? null : unlink(mode)}
          onClose={() => setMode(null)}
        />
      )}
    </>
  );
}

function focusLegend(node: HTMLLegendElement | null) {
  node?.focus();
}

function TransferForm({
  mode,
  runId,
  train,
  confirmation,
  onClose,
}: {
  mode: Mode;
  runId: string;
  train: Train;
  confirmation: string | null;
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
    const body = removing
      ? { ...change, remove: mode.id }
      : { ...change, add, skip_existing: mode === 'paste' };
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
          : mode !== 'paste'
            ? 'Seed link saved.'
            : receipt.added === 0
              ? (add.length === 1 ? 'Row 1' : 'Rows 1–' + add.length) + ' already linked, 0 new'
              : add.length - receipt.added + ' already linked, ' + receipt.added + ' new'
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
          <legend className="font-medium" tabIndex={-1} ref={focusLegend}>
            {confirmation}?
          </legend>
        ) : mode === 'paste' ? (
          <label className="block">
            Paste up to 200 rows without headers. Use tab-separated source and recipient run names
            or IDs, then optional mL and time with UTC offset. Add times when the same two runs have
            more than one transfer.
            <textarea
              autoFocus
              className={textareaClass}
              name="links"
              required
              placeholder={'Seed A\tRun 1\t50\t2026-12-10T15:30Z'}
            />
          </label>
        ) : (
          <div className="grid gap-3 sm:grid-cols-3">
            {chooseRun ? (
              <div className="min-w-0">
                {mode === 'source' ? 'Source run' : 'Recipient run'}
                {other ? (
                  <Button
                    autoFocus
                    type="button"
                    className="w-full"
                    variant="picker"
                    onClick={() => setOther('')}
                  >
                    <span className="truncate">
                      {train.runs.find((run) => run.id === other)?.name} · {other.slice(0, 8)}
                    </span>
                  </Button>
                ) : (
                  <PickerList
                    searchLabel={mode === 'source' ? 'Source run' : 'Recipient run'}
                    onSelect={setOther}
                    placeholder="Search runs"
                    items={train.runs
                      .filter((run) => run.id !== runId && run.status !== 'archived')
                      .map((run) => ({
                        id: run.id,
                        label: run.name,
                        keywords: run.id,
                        note: run.id.slice(0, 8),
                      }))}
                  />
                )}
              </div>
            ) : (
              <>
                <label>
                  Vial or cell bank
                  <Input autoFocus name="bank" required maxLength={200} />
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
