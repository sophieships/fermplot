import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { OptionSelect } from '@/components/option-select';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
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
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  runSetupsAPI,
  type SetupPreview,
  type TemplateReceipt,
} from '@/lib/api/endpoints/run-setups';
import type { RunReceipt } from '@/lib/api/endpoints/runs';
import { isAccessRefusal } from '@/lib/api/errors';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import { textareaClass } from '@/lib/textarea-class';
import { toast } from '@/lib/toast';
import { cn } from '@/lib/utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { invalidateRunListings } from '../lib/run-listings';
import { commandRefusal } from '../lib/run-write';
import { cellError, columns, parseTags, readFields, setupRow } from '../lib/setup-rows';
import { FollowUps } from './follow-ups';
import { type PasteError, SamplingTimes, SetupGrid } from './setup-grid';

interface DialogProps {
  runIds?: readonly string[];
  experimentId?: string;
  title: string;
  runId?: string;
  close: () => void;
  reload?: () => void;
}

export default function RunSetupDialog({
  title,
  runId,
  close,
  reload,
  runIds,
  experimentId,
}: DialogProps) {
  const { scopeKey } = useCurrentUser();
  const [busy, setBusy] = useState(false);
  const [follow, setFollow] = useState(!!(runIds || experimentId));
  const query = useQuery({
    enabled: !follow,
    queryKey: runKeys.setup(scopeKey, runId),
    queryFn: async ({ signal }) =>
      runId ? [await runSetupsAPI.preview(runId, signal)] : runSetupsAPI.templates(signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader reserveCloseSpace>
          <DialogTitle>{follow ? 'Plan follow-ups' : title}</DialogTitle>
          <DialogDescription className="sr-only">
            Check the copied settings before saving a template or starting drafts.
          </DialogDescription>
        </DialogHeader>
        {follow ? (
          <FollowUps
            copiedSettings={(preview, medium) => (
              <CopiedSettings preview={preview} medium={medium} />
            )}
            ids={runIds ?? (runId ? [runId] : [])}
            experimentId={experimentId}
            setBusy={setBusy}
            close={close}
            reload={reload}
          />
        ) : query.isPending ? (
          <div role="status">Loading settings…</div>
        ) : !query.data || isAccessRefusal(query.error) ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : (
          <>
            {runId && (
              <Button variant="outline" disabled={busy} onClick={() => setFollow(true)}>
                Plan follow-ups
              </Button>
            )}
            <SetupPicker
              initial={query.data}
              busy={busy}
              setBusy={setBusy}
              close={close}
              reload={reload}
            />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function SetupPicker({
  initial,
  busy,
  setBusy,
  close,
  reload,
}: Pick<DialogProps, 'close' | 'reload'> & {
  initial: SetupPreview[];
  busy: boolean;
  setBusy: (busy: boolean) => void;
}) {
  // Keep the reviewed digest and fields together through background refetches.
  const [previews] = useState(initial);
  const [selected, setSelected] = useState('');
  const preview = previews.find((item) => item.source.id === selected) ?? previews[0];
  if (!preview)
    return <div>Open a run and choose “New run like this one” to save your first template.</div>;
  return (
    <>
      {preview.source.kind === 'run' ? (
        <div className="text-sm break-words">
          Copy settings from <strong>{preview.name}</strong>
        </div>
      ) : (
        <OptionSelect
          aria-label="Run template"
          disabled={busy}
          value={preview.source.id}
          onChange={setSelected}
          options={previews.map((item) => ({
            value: item.source.id,
            label: `${item.name} · v${item.revision}`,
          }))}
        />
      )}
      <SetupForm
        key={preview.source.id}
        preview={preview}
        close={close}
        reload={reload}
        setBusy={setBusy}
      />
    </>
  );
}

function CopiedSettings({ preview, medium }: { preview: SetupPreview; medium?: string | null }) {
  const { setup, vessel } = preview;
  const omitted =
    medium !== undefined && medium !== setup.fields.medium ? (preview.medium_recipes ?? []) : [];
  const recipes = Object.values(setup.recipes).filter((r) => !omitted.includes(r.name));
  const facts = [
    ['Organism', setup.organism_code && humanizeCode(setup.organism_code)],
    [medium === undefined ? 'Vessel' : 'Source vessel', vessel],
    ['Mode', setup.operation_mode && humanizeCode(setup.operation_mode)],
    ['Time zone', setup.timezone],
    ['Solutions', recipes.map((recipe) => recipe.name).join(', ')],
    ['Metrics and units', setup.metrics.join(', ')],
  ];
  return (
    <div className="space-y-2 rounded-md border bg-muted/30 p-3 text-sm break-words">
      <dl className="grid gap-x-4 gap-y-2 sm:grid-cols-3">
        {facts.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd>{value || 'None'}</dd>
          </div>
        ))}
      </dl>
      {omitted.length > 0 && <div>Medium changed. Recipes left out: {omitted.join(', ')}</div>}
      {recipes.length > 0 && (
        <details>
          <summary className="cursor-pointer">Recipe details</summary>
          {recipes.map((recipe) => (
            <div key={recipe.name}>
              <strong>{recipe.name}</strong> ·{' '}
              {recipe.lines
                .map(
                  (line) =>
                    `${line.kind === 'species' ? line.species : setup.recipes[line.solution_id].name} ${line.value} ${line.unit}`
                )
                .join(', ') || 'No ingredients'}
            </div>
          ))}
        </details>
      )}
      {setup.design_conditions.length > 0 && (
        <div>Source design · {setup.design_conditions.join(', ')}</div>
      )}
      <div className="border-t pt-2">
        <strong>Starts empty</strong> · Files, readings, events, additions, notes, results, dates,
        samples, bottle changes, declared volume and gas sources, calibrations, opening amounts and
        solution lots
      </div>
      {medium === undefined && (
        <div>Drafts start unassigned. Experiment factors take precedence in analysis.</div>
      )}
    </div>
  );
}

function SetupForm({
  preview,
  close,
  reload,
  setBusy,
}: Pick<DialogProps, 'close' | 'reload'> & {
  preview: SetupPreview;
  setBusy: (busy: boolean) => void;
}) {
  const { source, setup } = preview;
  const fromRun = source.kind === 'run';
  const [mode, setMode] = useState('one');
  const many = mode === 'many';
  const saving = mode === 'save';
  const defaultPrefix = fromRun ? preview.name.replace(/ [0-9]+$/, '') : preview.name;
  const [prefix, setPrefix] = useState(defaultPrefix);
  const number = (index: number) =>
    String(
      BigInt(prefix.trim() === defaultPrefix ? preview.next_number : '1') + BigInt(index)
    ).padStart(2, '0');
  const [name, setName] = useState(() => `${defaultPrefix} ${number(0)}`);
  const [templateName, setTemplateName] = useState(preview.name);
  const [times, setTimes] = useState(setup.fields.planned_sampling_times ?? '');
  const [feeds, setFeeds] = useState(setup.fields.planned_feeds ?? '');
  const [tags, setTags] = useState(setup.fields.tags.join('\n'));
  const [rows, setRows] = useState(() => [setupRow(setup.fields)]);
  const singleError = useState<PasteError | null>(null);
  const batchError = useState<PasteError | null>(null);
  const [pasteError, setPasteError] = many ? batchError : singleError;
  const [batch, setBatch] = useState<typeof rows>([]);
  const values = many ? batch : rows;
  const names = values.map((_, i) =>
    many ? `${prefix.trim()} ${number(i)}` : saving ? templateName.trim() : name.trim()
  );
  const tagList = parseTags(tags);
  const invalidName = names.some((next) => !next || next.length > 255) || (many && !prefix.trim());
  const invalidTag = tagList.some((tag) => tag.length > 255);
  const invalid =
    !!pasteError ||
    invalidName ||
    invalidTag ||
    values.some((row) => columns.some(([key]) => cellError(key, row)));
  const client = useQueryClient();
  const { scopeKey } = useCurrentUser();
  const navigate = useNavigate();
  const command = useReceiptCommand<RunReceipt | TemplateReceipt>({
    invalidate: [],
    refusal: commandRefusal('Starting runs and editing templates requires the scientist role.'),
  });

  async function remove() {
    setBusy(true);
    try {
      const result = await command.run(commandSignature('run_template.delete', [source]), (key) =>
        runSetupsAPI.remove(source, key)
      );
      if (result) {
        void client.invalidateQueries({ queryKey: runKeys.setup(scopeKey) });
        toast.success(`Deleted template “${preview.name}”`);
        close();
      }
    } finally {
      setBusy(false);
    }
  }

  async function submit() {
    if (invalid || command.busy) return;
    const fields = values.map((row) => readFields(row, tagList, feeds, times));
    setBusy(true);
    try {
      if (saving) {
        const body = { source, name: names[0], fields: fields[0] };
        const result = await command.run(commandSignature('run_template.save', [body]), (key) =>
          runSetupsAPI.save(body, key)
        );
        if (!result) return;
        void client.invalidateQueries({ queryKey: runKeys.setup(scopeKey) });
        toast.success(`Saved template “${names[0]}”`);
        close();
      } else {
        const body = { source, runs: fields.map((field, i) => ({ ...field, name: names[i] })) };
        const result = await command.run(commandSignature('run.start', [body]), (key) =>
          runSetupsAPI.start(body, key)
        );
        if (!result) return;
        invalidateRunListings(client, scopeKey);
        close();
        if (many) {
          toast.success(`Created ${fields.length} drafts`);
          if (reload) reload();
          else void navigate({ to: '/runs' });
        } else void navigate({ to: '/runs/$id', params: { id: result.result.id } });
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-w-0 space-y-4">
      <ToggleGroup
        type="single"
        variant="segmented"
        aria-label="Action"
        disabled={command.busy}
        value={mode}
        onValueChange={(next) => {
          if (!next) return;
          if (next === 'many' && !batch.length) setBatch([rows[0], rows[0]]);
          setMode(next);
        }}
      >
        <ToggleGroupItem value="one">One run</ToggleGroupItem>
        <ToggleGroupItem value="many">Many runs</ToggleGroupItem>
        <ToggleGroupItem value="save">
          {fromRun ? 'Save as template' : 'Edit template'}
        </ToggleGroupItem>
      </ToggleGroup>
      <CopiedSettings preview={preview} />
      <fieldset className="min-w-0 space-y-3" disabled={command.busy}>
        <div className="grid gap-1.5">
          <Label htmlFor="setup-name">
            {many
              ? `Name prefix + ${number(0)}, ${number(1)}, …`
              : saving
                ? 'Template name'
                : 'Run name'}
          </Label>
          <Input
            id="setup-name"
            aria-invalid={invalidName}
            value={many ? prefix : saving ? templateName : name}
            onChange={(event) =>
              (many ? setPrefix : saving ? setTemplateName : setName)(event.target.value)
            }
          />
          {invalidName && (
            <span className="text-destructive text-xs">
              Enter a name of 1–{many ? 254 - number(values.length - 1).length : 255} characters.
            </span>
          )}
        </div>
        <SetupGrid
          pasteError={pasteError}
          onPasteError={setPasteError}
          rows={values}
          base={rows[0]}
          names={names}
          many={many}
          organism={setup.organism_code}
          onChange={many ? setBatch : setRows}
        />
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="grid gap-1.5">
            <Label htmlFor="setup-feeds">Planned feeds</Label>
            <textarea
              id="setup-feeds"
              className={cn(textareaClass, 'min-h-12')}
              rows={2}
              value={feeds}
              maxLength={2000}
              onChange={(event) => setFeeds(event.target.value)}
            />
          </div>
          <SamplingTimes value={times} onChange={setTimes} />
          <div className="grid gap-1.5">
            <Label htmlFor="setup-tags">Tags · one per line</Label>
            <textarea
              id="setup-tags"
              className={cn(textareaClass, 'min-h-12')}
              rows={2}
              value={tags}
              onChange={(event) => setTags(event.target.value)}
            />
            {invalidTag && (
              <span className="text-destructive text-xs">Use up to 255 characters per tag.</span>
            )}
          </div>
        </div>
      </fieldset>
      {command.error && (
        <div role="alert" className="text-destructive text-sm">
          {command.error}
        </div>
      )}
      <div className="sticky -bottom-6 z-20 -mx-6 bg-background">
        <DialogFooter variant="bordered">
          {saving && !fromRun && (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button variant="destructive" className="sm:mr-auto" disabled={command.busy}>
                  Delete template
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Delete “{preview.name}”?</AlertDialogTitle>
                  <AlertDialogDescription>
                    Existing runs keep their settings and template history. This cannot be undone.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction onClick={() => void remove()}>
                    Delete template
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}
          <Button variant="outline" disabled={command.busy} onClick={close}>
            Cancel
          </Button>
          <Button disabled={invalid || command.busy} onClick={() => void submit()}>
            {command.busy
              ? 'Saving…'
              : saving
                ? 'Save template'
                : many
                  ? `Create ${values.length} runs`
                  : 'Create run'}
          </Button>
        </DialogFooter>
      </div>
    </div>
  );
}
