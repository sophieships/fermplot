import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { lazy, Suspense, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { ScaleColumns } from '@/components/scale-columns';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type Assignment,
  type RunScale,
  scaleAPI,
  scaleQuery,
} from '@/lib/api/endpoints/run-scale';
import { formatMeasurement } from '@/lib/format-measurement';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal } from '../lib/run-write';
import { type Bounds, QuantityPlot } from './quantity-plot';
import { ScaleVesselForm } from './scale-vessel-form';

const Volume = lazy(() =>
  import('./run-volume-dialog').then((m) => ({ default: m.RunVolumeDialog }))
);

type Props = { runId: string; dataRevision: string; catalogFingerprint: string; canEdit: boolean };

export default function RunScalePanel(props: Props) {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    ...scaleQuery(scopeKey, props.runId, props.dataRevision, props.catalogFingerprint),
    placeholderData: (prior, previous) =>
      previous?.queryKey[1] === scopeKey && previous.queryKey[2] === props.runId
        ? prior
        : undefined,
  });
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (!query.data || (!props.canEdit && !query.data.window)) return null;
  return <ScaleDetails {...props} data={query.data} />;
}

function ScaleDetails({ runId, data, canEdit }: Props & { data: RunScale }) {
  const { scopeKey } = useCurrentUser();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [vesselForm, setVesselForm] = useState<'new' | 'edit' | null>(null);
  const [volume, setVolume] = useState(false);
  const { window, vessel_id: vessel } = data;
  const empty = !vessel && !data.has_channels;
  const equipment = useQuery({
    queryKey: runKeys.vessels(scopeKey),
    queryFn: ({ signal }) => scaleAPI.vessels(signal),
    enabled: canEdit && (empty || open),
  });
  const command = useReceiptCommand({
    invalidate: [runKeys.detail(scopeKey, runId), runKeys.scale(scopeKey, runId)],
    refusal: commandRefusal('A scientist can edit the vessel and window.'),
    onReceipt: () => setEditing(false),
  });
  function save(body: Assignment) {
    void command.run(commandSignature('run.vessel.set', [runId, body]), (key) =>
      scaleAPI.assign(runId, body, key)
    );
  }
  if (empty && !equipment.data?.length && !equipment.error) return null;
  const selected = equipment.data?.find((item) => item.id === vessel);
  const edit = canEdit && (editing || !window || !!vesselForm);
  return (
    <details
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
      className="rounded-lg border bg-card text-sm"
    >
      <summary className="cursor-pointer px-4 py-3 font-medium">
        {empty ? 'Choose a vessel' : 'Equipment scale'}
        {data.vessel_name && (
          <span className="ml-3 font-normal text-muted-foreground">{data.vessel_name}</span>
        )}
        {window && (
          <span className="ml-3 tabular-nums">
            {window.start_hours}–{window.end_hours} h
          </span>
        )}
      </summary>
      {open && (
        <div className="space-y-3 border-t px-4 py-4">
          {command.error && <p role="alert">{command.error}</p>}
          {equipment.isError && (
            <LoadError error={equipment.error} onRetry={() => void equipment.refetch()} />
          )}
          {edit && (
            <>
              {vesselForm && (vesselForm === 'new' || selected) && (
                <ScaleVesselForm
                  runId={runId}
                  initial={vesselForm === 'new' ? null : (selected ?? null)}
                  close={() => setVesselForm(null)}
                  assign={(id) => save({ vessel_id: id })}
                />
              )}
              <div
                hidden={!!vesselForm && (vesselForm === 'new' || !!selected)}
                className="space-y-3"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex flex-wrap items-center gap-2">
                    Vessel
                    <select
                      className="h-9 rounded-md border bg-background px-2"
                      value={vessel ?? ''}
                      disabled={!equipment.data || command.busy}
                      onChange={(e) => {
                        if (
                          !window ||
                          confirm(
                            'Changing the vessel clears the saved equipment window. Continue?'
                          )
                        )
                          save({ vessel_id: e.target.value });
                      }}
                    >
                      <option value="" disabled>
                        Choose a vessel
                      </option>
                      {equipment.data?.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name} · {item.total_volume_l} L
                        </option>
                      ))}
                    </select>
                  </label>
                  {selected && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={command.busy}
                      onClick={() => setVesselForm('edit')}
                    >
                      Edit vessel
                    </Button>
                  )}
                  {!window && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={command.busy}
                      onClick={() => setVesselForm('new')}
                    >
                      New vessel
                    </Button>
                  )}
                </div>
                {vessel && data.has_channels && (
                  <WindowForm
                    key={vessel}
                    data={data}
                    save={save}
                    busy={command.busy}
                    close={() => setEditing(false)}
                  />
                )}
                {vessel && !data.has_channels && (
                  <Link
                    className="underline"
                    to="/runs/$id"
                    params={{ id: runId }}
                    search={{ tab: 'data' }}
                  >
                    Agitation and airflow missing · Review data
                  </Link>
                )}
              </div>
            </>
          )}
          {!edit && window && (
            <>
              <dl className="divide-y">
                {data.means.map((m) => (
                  <div className="flex flex-wrap justify-between gap-2 py-2" key={m.metric}>
                    <dt>{m.label}</dt>
                    <dd className="tabular-nums">
                      {m.value != null ? (
                        <>
                          <strong>
                            {formatMeasurement(
                              m.value,
                              m.unit === '1' ? '(dimensionless)' : m.unit
                            )}
                          </strong>{' '}
                          <span className="ml-2 text-xs text-muted-foreground">
                            {m.readings} readings{m.skipped > 0 && ` · ${m.skipped} skipped`}
                          </span>
                        </>
                      ) : (
                        <>
                          {m.reason}
                          {m.readings > 0 && m.skipped > 0 && ` · ${m.skipped} skipped`}{' '}
                          {m.repair === 'channels' ? (
                            <Link
                              className="underline"
                              to="/runs/$id"
                              params={{ id: runId }}
                              search={{ tab: 'data' }}
                            >
                              Review data
                            </Link>
                          ) : (
                            canEdit && (
                              <button
                                type="button"
                                className="min-h-6 underline"
                                onClick={() =>
                                  m.repair === 'volume'
                                    ? setVolume(true)
                                    : m.repair === 'vessel'
                                      ? setVesselForm('edit')
                                      : setEditing(true)
                                }
                              >
                                {m.repair === 'volume'
                                  ? 'Set volume source'
                                  : m.repair === 'vessel'
                                    ? 'Review vessel'
                                    : 'Edit window and conditions'}
                              </button>
                            )
                          )}
                        </>
                      )}
                    </dd>
                  </div>
                ))}
              </dl>
              {data.warning && <p className="font-medium">{data.warning}</p>}
              <p className="text-xs text-muted-foreground">
                Time-weighted mean of each calculated value, using trapezoids between readings.
              </p>
              <p className="text-xs text-muted-foreground">{data.assumptions.join(' · ')}</p>
              <details>
                <summary className="min-h-6 cursor-pointer font-medium">Excel columns</summary>
                <ScaleColumns />
              </details>
              {canEdit && (
                <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
                  Edit scale window
                </Button>
              )}
            </>
          )}
          {volume && (
            <Suspense>
              <Volume runId={runId} open onOpenChange={setVolume} />
            </Suspense>
          )}
        </div>
      )}
    </details>
  );
}

function WindowForm({
  data,
  save,
  close,
  busy,
}: {
  data: RunScale;
  save: (body: Assignment) => void;
  close: () => void;
  busy: boolean;
}) {
  const { window, suggested, points } = data;
  const [bounds, setBounds] = useState<Bounds>(
    window
      ? [String(window.start_hours), String(window.end_hours)]
      : [String(suggested?.[0] ?? ''), String(suggested?.[1] ?? '')]
  );
  const [start, end] = bounds.map(Number);
  const fields = {
    volume_l: 'Fixed working volume (L)',
    pressure_atm: 'Absolute pressure (atm)',
    viscosity_cp: 'Viscosity (cP)',
  } as const;
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        function optional(key: string) {
          return form.get(key) ? Number(form.get(key)) : null;
        }
        save({
          vessel_id: data.vessel_id,
          scale_window: {
            start_hours: start,
            end_hours: end,
            volume_l: optional('volume_l'),
            pressure_atm: optional('pressure_atm'),
            viscosity_cp: optional('viscosity_cp'),
          },
        });
      }}
    >
      {points.length > 0 && (
        <QuantityPlot
          series={{
            name: 'Agitation',
            unit: 'RPM',
            points,
            reading_count: data.reading_count,
            limits: [],
          }}
          bounds={bounds}
          onChange={setBounds}
        />
      )}
      <div className="flex flex-wrap items-end gap-3">
        {(['Start (h)', 'End (h)'] as const).map((label, i) => (
          <label key={label}>
            {label}
            <Input
              className="w-28"
              required
              type="number"
              step="any"
              value={bounds[i]}
              onChange={(e) =>
                setBounds(i === 0 ? [e.target.value, bounds[1]] : [bounds[0], e.target.value])
              }
            />
          </label>
        ))}
        {suggested && (
          <Button
            type="button"
            variant="outline"
            onClick={() => setBounds([String(suggested[0]), String(suggested[1])])}
          >
            Suggested window
          </Button>
        )}
      </div>
      <fieldset className="flex flex-wrap gap-3">
        <legend className="mb-1 text-xs text-muted-foreground">
          Optional values override the run readings
        </legend>
        {Object.entries(fields).map(([key, label]) => (
          <label key={key}>
            {label}
            <Input
              type="number"
              step="any"
              min={Number.MIN_VALUE}
              name={key}
              defaultValue={window?.[key as keyof typeof fields] ?? ''}
            />
          </label>
        ))}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" size="sm" disabled={busy || !bounds.every(Boolean) || !(end > start)}>
          Save scale window
        </Button>
        {window && (
          <>
            <Button variant="outline" type="button" size="sm" onClick={close}>
              Cancel
            </Button>
            <Button
              variant="ghost"
              type="button"
              size="sm"
              disabled={busy}
              onClick={() => save({ vessel_id: data.vessel_id, scale_window: null })}
            >
              Remove window
            </Button>
          </>
        )}
      </div>
    </form>
  );
}
