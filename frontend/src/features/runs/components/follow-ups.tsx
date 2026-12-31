import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { runSetupsAPI, type SetupPreview } from '@/lib/api/endpoints/run-setups';
import { isAPIError } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { getApiErrorMessage } from '@/lib/error-utils';
import { runKeys } from '@/lib/run-query-keys';
import { textareaClass } from '@/lib/textarea-class';
import { metricNameWithoutUnit } from '@/lib/units';
import { useCurrentUser } from '@/providers/auth-provider';
import {
  available,
  type Choices,
  choices,
  type Design,
  type Draft,
  destination,
  draft,
  readDesign,
  resolve,
  settings,
  unitLabel,
} from '../lib/follow-ups';
import { invalidateRunListings } from '../lib/run-listings';
import { commandRefusal } from '../lib/run-write';
import { MAX_RUNS } from '../lib/setup-rows';
import { type PasteError, SamplingTimes, SetupGrid } from './setup-grid';
import { VesselSheetsButton } from './vessel-sheets-button';

type Props = {
  copiedSettings: (source: SetupPreview, medium: string | null) => React.ReactNode;
  ids: readonly string[];
  experimentId?: string;
  setBusy: (busy: boolean) => void;
  close: () => void;
  reload?: () => void;
};
const selectClass = 'h-9 min-w-0 w-full rounded-md border border-input bg-background px-2 text-sm';
const options = { gcTime: 0, retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false };

export function FollowUps(props: Props) {
  const { scopeKey } = useCurrentUser();
  const [id, setId] = useState(props.experimentId ?? '');
  const [locked, setLocked] = useState(false);
  const all = useQuery({
    ...options,
    queryKey: runKeys.followUps(scopeKey, props.ids),
    queryFn: ({ signal }) => choices(props.ids, signal),
  });
  const design = useQuery({
    ...options,
    queryKey: runKeys.followUps(scopeKey, [], id),
    queryFn: ({ signal }) => readDesign(id, signal),
    enabled: !!id,
  });
  if (all.error) return <LoadError error={all.error} onRetry={() => void all.refetch()} />;
  if (!all.data) return <div role="status">Loading settings…</div>;
  const eligible = all.data.experiments.filter((e) => e.editable && e.planned_unit_count > 0);
  return (
    <div className="min-w-0 space-y-3 text-sm">
      {!eligible.length ? (
        <div>Create planned units in an active or planned experiment first.</div>
      ) : (
        <label className="grid gap-1">
          Experiment
          <select
            className={selectClass}
            value={id}
            disabled={locked}
            onChange={(e) => setId(e.target.value)}
          >
            <option value="">Choose an experiment</option>
            {eligible.map((e) => (
              <option key={e.id} value={e.id}>
                {e.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {design.error ? (
        <LoadError error={design.error} onRetry={() => void design.refetch()} />
      ) : (
        id &&
        (design.data ? (
          design.data.units.length ? (
            <Batch key={id} all={all.data} design={design.data} {...props} lock={setLocked} />
          ) : (
            <div>Add planned units first.</div>
          )
        ) : (
          <div role="status">Loading planned units…</div>
        ))
      )}
    </div>
  );
}

function Batch({
  copiedSettings,
  all,
  design,
  setBusy,
  close,
  lock,
  reload,
}: Props & { all: Choices; design: Design; lock: (busy: boolean) => void }) {
  const { units, experiment } = design;
  const free = units.filter(available);
  const [rows, setRows] = useState(() =>
    all.seed.length
      ? all.seed.map((source, i) =>
          draft(
            units.find((u) => u.current_run_id === source.source.id) ??
              free[i] ??
              units[i % units.length],
            i,
            source
          )
        )
      : [draft(free[0] ?? units[0], 0)]
  );
  const [index, select] = useState(0);
  const [paste, setPaste] = useState<PasteError | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const command = useReceiptCommand<Awaited<ReturnType<typeof runSetupsAPI.start>>>({
    invalidate: [],
    onSettled: () => lock(false),
    onReceipt: () => lock(true),
    refusal: (failure) =>
      isAPIError(failure) && failure.status === 412
        ? { error: 'The design changed. Reopen the planner to review the current units.' }
        : commandRefusal('Creating drafts requires the scientist role.')(failure),
  });
  if (command.receipt)
    return (
      <div className="flex flex-wrap items-center gap-3">
        <strong>{countLabel(rows.length, 'draft')} created</strong>
        <VesselSheetsButton ids={command.receipt.run_ids} />
        <Button onClick={close}>Done</Button>
      </div>
    );
  const current = rows[index];
  const resolved = rows.map((row) => resolve(row, design));
  const { plan, fixed, payload } = resolved[index];
  const vessel = all.vessels.find((v) => v.id === current.source?.vessel_id);
  const vesselNote =
    vessel && vessel.id !== current.vessel
      ? `Copied from ${vessel.name} · ${vessel.total_volume_l} L`
      : undefined;
  const used = new Set(rows.filter((row) => !row.copy).map((row) => row.unit.id));
  const remaining = free.filter((unit) => !used.has(unit.id)).slice(0, MAX_RUNS - rows.length);
  const names = new Set(rows.map((row) => row.name.trim().toLowerCase()));
  const invalid = resolved.findIndex((row) => row.error);
  const issue =
    error ||
    (invalid >= 0
      ? 'Run ' + (invalid + 1) + ' · ' + resolved[invalid].error
      : names.size !== rows.length
        ? 'Give each run a different name.'
        : used.size !== rows.filter((r) => !r.copy).length
          ? 'Choose a free unit only once or make a copy.'
          : '');
  function update(delta: Partial<Draft>) {
    setRows(rows.map((r, i) => (i === index ? { ...r, ...delta } : r)));
  }
  async function changeSource(id: string) {
    setLoading(true);
    setError('');
    setPaste(null);
    try {
      const source =
        all.templates.find((t) => t.source.id === id) ??
        all.seed.find((s) => s.source.id === id) ??
        (id ? await runSetupsAPI.preview(id, new AbortController().signal) : undefined);
      update({ ...settings(source), usePlan: {} });
    } catch (failure) {
      setError(getApiErrorMessage(failure));
    } finally {
      setLoading(false);
    }
  }
  async function submit() {
    const body = {
      source: null,
      experiment: { id: experiment.id, record_revision: experiment.record_revision },
      runs: resolved.map((r) => r.payload),
    };
    setBusy(true);
    lock(true);
    try {
      const receipt = await command.run(commandSignature('run.start', [body]), (key) =>
        runSetupsAPI.start(body, key)
      );
      if (receipt) {
        invalidateRunListings(client, scopeKey);
        reload?.();
      }
    } finally {
      setBusy(false);
    }
  }
  const disabled = command.busy || command.uncertain || loading;
  return (
    <>
      {rows.length > 1 && (
        <details className="rounded-md border p-2">
          <summary className="cursor-pointer">Review all {rows.length} drafts</summary>
          <ol className="divide-y">
            {rows.map((r, i) => (
              <li
                key={i}
                className="grid grid-cols-2 gap-2 py-2 [overflow-wrap:anywhere] sm:grid-cols-3"
              >
                <strong>
                  {i + 1} · {r.name}
                </strong>
                <span>
                  {r.copy ? r.label : unitLabel(r.unit)} ·{' '}
                  {all.vessels.find((v) => v.id === r.vessel)?.name ?? 'No vessel'}
                </span>
                <span className="col-span-2 sm:col-span-1">
                  {resolved[i].plan.map(({ cell, copied, display }) => (
                    <span key={cell.id} className="block">
                      {cell.factor_version.name} · {copied} → {display}
                      {cell.separate &&
                        ` · Setpoint ${resolved[i].payload[cell.separate] ?? 'unset'} ${cell.symbol}`}
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ol>
        </details>
      )}
      <fieldset disabled={disabled} className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <strong>
            Drafts · {rows.length} / {MAX_RUNS}
          </strong>
          <Button
            size="sm"
            variant="outline"
            disabled={!!paste || rows.length >= MAX_RUNS}
            onClick={() => {
              const unit = remaining[0] ?? current.unit;
              setRows([
                ...rows,
                {
                  ...current,
                  vessel: '',
                  ...(current.copy
                    ? {
                        label: `Copy ${rows.length + 1} of ${unitLabel(current.unit)}`.slice(
                          0,
                          120
                        ),
                      }
                    : destination(unit, !remaining.length)),
                  name: draft(current.copy ? current.unit : unit, rows.length, current.source).name,
                },
              ]);
              select(rows.length);
            }}
          >
            Add run
          </Button>
          {remaining.length > 0 && (
            <Button
              variant="outline"
              size="sm"
              disabled={!!paste}
              onClick={() => {
                setRows([
                  ...rows,
                  ...remaining.map((unit, i) => ({
                    ...current,
                    vessel: '',
                    ...destination(unit),
                    name: draft(unit, i + rows.length, current.source).name,
                  })),
                ]);
              }}
            >
              Add {countLabel(remaining.length, 'free unit')}
            </Button>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {rows.map((r, i) => (
            <Button
              key={i}
              size="sm"
              variant={index === i ? 'default' : 'outline'}
              disabled={!!paste}
              aria-label={'Edit run ' + (i + 1) + ' · ' + r.name}
              aria-pressed={index === i}
              onClick={() => {
                setError('');
                select(i);
              }}
            >
              {i + 1}
              {resolved[i].error ? ' !' : ''}
            </Button>
          ))}
        </div>
        <div className="grid min-w-0 gap-3 sm:grid-cols-2">
          <label className="grid min-w-0 gap-1">
            Run name
            <Input
              maxLength={255}
              value={current.name}
              onChange={(e) => update({ name: e.target.value })}
            />
          </label>
          <label className="grid min-w-0 gap-1">
            Source settings
            <select
              className={selectClass}
              value={current.source?.source.id ?? ''}
              onChange={(e) => void changeSource(e.target.value)}
            >
              <option value="">Empty settings</option>
              {all.templates.map((t) => (
                <option key={t.source.id} value={t.source.id}>
                  Template · {t.name}
                </option>
              ))}
              {all.runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} · {r.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          <label className="grid min-w-0 gap-1">
            Vessel
            <select
              className={selectClass}
              value={current.vessel}
              onChange={(e) => update({ vessel: e.target.value })}
            >
              <option value="">Unassigned</option>
              {all.vessels.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} · {v.total_volume_l} L
                </option>
              ))}
            </select>
          </label>
          <label className="grid min-w-0 gap-1">
            Planned unit
            <select
              className={selectClass}
              value={current.unit.id}
              onChange={(e) => {
                const unit = units.find((u) => u.id === e.target.value);
                if (unit) update(destination(unit, used.has(unit.id) || !available(unit)));
              }}
            >
              {units.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.position} · {unitLabel(u)}
                  {!available(u) ? ' · copy only' : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              disabled={!available(current.unit)}
              checked={current.copy}
              onChange={(e) => update({ copy: e.target.checked, usePlan: {} })}
            />
            Copy as a new treatment unit
          </label>
          {current.copy && (
            <label className="grid gap-1">
              New unit name
              <Input
                maxLength={120}
                value={current.label}
                onChange={(e) => update({ label: e.target.value })}
              />
            </label>
          )}
        </div>
        {current.source && copiedSettings(current.source, payload.medium)}
        {plan.length > 0 && (
          <div className="grid grid-cols-3 items-center gap-2 rounded-md border p-3 [overflow-wrap:anywhere]">
            <strong>Factor</strong>
            <strong>Copied setting</strong>
            <strong>New run · planned</strong>
            {plan.map(({ cell, setting, copied, value, display }) => {
              const factor = cell.factor_version;
              const change = (v: string) =>
                update({ edits: { ...current.edits, [cell.factor_id]: v } });
              return (
                <div key={cell.id} className="contents">
                  <span>
                    {metricNameWithoutUnit(factor.name, cell.symbol)} {cell.symbol}
                  </span>
                  <span>
                    {copied}
                    {vesselNote && (setting === 'agitation_rpm' || setting === 'planned_feeds') && (
                      <small className="block">{vesselNote}</small>
                    )}
                  </span>
                  {!current.copy ? (
                    <strong>{display}</strong>
                  ) : factor.levels ? (
                    <select
                      aria-label={'Planned ' + factor.name}
                      className={selectClass}
                      value={value}
                      onChange={(e) => change(e.target.value)}
                    >
                      {factor.levels.map((level) => (
                        <option key={level}>{level}</option>
                      ))}
                    </select>
                  ) : (
                    <Input
                      aria-label={'Planned ' + factor.name}
                      value={value}
                      onChange={(e) => change(e.target.value)}
                    />
                  )}
                  {cell.separate && (
                    <label className="col-span-3 grid gap-1">
                      {factor.name} is separate. Draft{' '}
                      {cell.separate === 'temperature_c' ? 'temperature' : 'agitation'}
                      <select
                        className={selectClass}
                        value={current.usePlan[cell.factor_id] ?? ''}
                        onChange={(e) =>
                          update({
                            usePlan: { ...current.usePlan, [cell.factor_id]: e.target.value },
                          })
                        }
                      >
                        <option value="">Choose a setpoint</option>
                        <option value="setting">Use the run setting</option>
                        <option value="planned">Use {display}</option>
                      </select>
                    </label>
                  )}
                </div>
              );
            })}
          </div>
        )}
        <SetupGrid
          key={index}
          rows={[current.row]}
          base={current.row}
          fixed={fixed}
          vesselNote={vesselNote}
          names={[current.name]}
          many={false}
          organism={current.source?.setup.organism_code ?? null}
          onChange={([row]) => update({ row })}
          pasteError={paste}
          onPasteError={setPaste}
        />
        <div className="grid gap-3 sm:grid-cols-2">
          {!fixed.includes('planned_feeds') && (
            <label className="grid gap-1">
              Planned feeds
              {vesselNote && <span className="text-xs">{vesselNote}</span>}
              <textarea
                className={textareaClass}
                rows={2}
                value={current.feeds}
                maxLength={2000}
                onChange={(e) => update({ feeds: e.target.value })}
              />
            </label>
          )}
          <label className="grid gap-1">
            Tags · one per line
            <textarea
              className={textareaClass}
              rows={2}
              value={current.tags}
              onChange={(e) => update({ tags: e.target.value })}
            />
          </label>
          <SamplingTimes value={current.times} onChange={(times) => update({ times })} />
        </div>
        {rows.length > 1 && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setRows(rows.filter((_, i) => i !== index));
              select(Math.max(0, index - 1));
              setPaste(null);
            }}
          >
            Remove run {index + 1}
          </Button>
        )}
      </fieldset>
      <div className="sticky -bottom-6 -mx-6 space-y-2 border-t bg-background px-6 py-3">
        {experiment.status === 'planned' && (
          <strong>The first assignment starts this experiment.</strong>
        )}
        {(issue || command.error) && (
          <div role="alert" className="text-destructive">
            {issue || command.error}
          </div>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" disabled={command.busy} onClick={close}>
            Cancel
          </Button>
          <Button
            disabled={!!issue || !!paste || command.busy || loading}
            onClick={() => void submit()}
          >
            {command.busy
              ? 'Creating…'
              : command.uncertain
                ? 'Retry'
                : 'Create ' + countLabel(rows.length, 'draft')}
          </Button>
        </div>
      </div>
    </>
  );
}
