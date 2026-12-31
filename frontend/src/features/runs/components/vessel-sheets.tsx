import { useQuery } from '@tanstack/react-query';
import { generate } from 'lean-qr';
import { useLayoutEffect, useRef } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runSetupsAPI } from '@/lib/api/endpoints/run-setups';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { runKeys } from '@/lib/run-query-keys';
import { seedBankLabel } from '@/lib/run-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { plannedUnits } from '../lib/planned-units';
import { corpusValue } from '../lib/run-corpus';
import { columns } from '../lib/setup-rows';
import './vessel-sheets.css';

async function sheets(ids: readonly string[], signal: AbortSignal) {
  const train = await runsAPI.seedTrain();
  const runs = new Map(train.runs.map((run) => [run.id, run.name]));
  const designs = new Map<string, Promise<Map<string | null, string[]>>>();
  async function design(id: string) {
    const [experiment, { units }] = await Promise.all([
      experimentsAPI.get(id, { signal }),
      plannedUnits(id, signal),
    ]);
    return new Map(
      units.map((unit) => [
        unit.current_run_id,
        [experiment.name, unit.label || 'Unit at position ' + unit.position],
      ])
    );
  }
  async function load(id: string) {
    const [run, preview] = await Promise.all([
      runsAPI.get(id, { signal }),
      runSetupsAPI.preview(id, signal),
    ]);
    const { experiment_id: experiment } = run;
    if (experiment && !designs.has(experiment)) designs.set(experiment, design(experiment));
    const home = experiment && (await designs.get(experiment))?.get(id);
    if (run.data_revision !== preview.revision || (experiment && !home))
      throw new Error('Run details changed. Reload the sheets.');
    const seed = train.links
      .filter((link) => link.run_id === id)
      .map((link) =>
        [
          link.source_run_id
            ? (runs.get(link.source_run_id) ?? link.source_run_id)
            : seedBankLabel(link),
          link.volume_ml != null && link.volume_ml + ' mL',
        ]
          .filter(Boolean)
          .join(' · ')
      )
      .join(', ');
    return { id, preview, home, seed, times: corpusValue(run.metadata, 'planned_sampling_times') };
  }
  const result = [];
  for (let i = 0; i < ids.length; i += 4)
    result.push(...(await Promise.all(ids.slice(i, i + 4).map(load))));
  return result;
}

function Sheet({ sheet }: { sheet: Awaited<ReturnType<typeof sheets>>[number] }) {
  const {
    id,
    preview: { name, vessel, setup },
    home,
    seed,
    times,
  } = sheet;
  const url = new URL('/runs/' + id, window.location.origin).href;
  const page = useRef<HTMLElement>(null);
  const qr = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const node = page.current;
    if (!node || !qr.current) return;
    generate(url).toCanvas(qr.current);
    // Letter has the shorter printable height. Measure wrapped text before scaling each sheet.
    node.style.zoom = '1';
    node.style.zoom = String(Math.min(1, (254 * 96) / 25.4 / node.offsetHeight));
  }, [url]);
  return (
    <article data-vessel-sheet ref={page}>
      <header>
        <div>
          <strong>fermPlot / Vessel sheet</strong>
          <h1>{name}</h1>
          <div>{url}</div>
        </div>
        <canvas ref={qr} aria-label="Run address" />
      </header>
      <dl>
        {[
          ['Vessel', vessel],
          ['Experiment', home?.[0]],
          ['Planned unit', home?.[1]],
          ['Seed', seed],
          ...columns.map(([key, label]) => [label, setup.fields[key]]),
        ].map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <dl data-plans>
        <div>
          <dt>Planned factors</dt>
          <dd>{home && setup.design_conditions.join('   /   ')}</dd>
        </div>
        <div>
          <dt>Planned feeds</dt>
          <dd>{setup.fields.planned_feeds}</dd>
        </div>
        <div>
          <dt>Sampling times</dt>
          <dd>{times}</dd>
        </div>
      </dl>
      <h2>Samples</h2>
      <table>
        <thead>
          <tr>
            <th>Time</th>
            <th>OD</th>
            <th>Offline values and units</th>
            <th>Initials</th>
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: 8 }, (_, i) => (
            <tr key={i}>
              <td />
              <td />
              <td />
              <td />
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Remarks</h2>
      <hr />
      <hr />
      <hr />
    </article>
  );
}

export default function VesselSheets({
  ids,
  close,
}: {
  ids: readonly string[];
  close: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const query = useQuery({
    queryKey: runKeys.sheets(scopeKey, ids),
    queryFn: ({ signal }) => sheets(ids, signal),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  return (
    <Dialog open onOpenChange={close}>
      <DialogContent data-sheet-dialog className="min-w-0 sm:max-w-4xl">
        <div className="flex items-center gap-4 pr-6">
          <DialogTitle>Vessel sheets</DialogTitle>
          <DialogDescription className="sr-only">
            One sheet per run, on A4 or Letter.
          </DialogDescription>
          <Button disabled={!query.data || !!query.error} onClick={() => window.print()}>
            Print
          </Button>
        </div>
        {query.error ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : query.data ? (
          <div data-sheet-pages className="min-w-0 max-h-[75dvh] overflow-auto bg-muted p-3">
            {query.data.map((sheet) => (
              <Sheet key={sheet.id} sheet={sheet} />
            ))}
          </div>
        ) : (
          <div role="status">Loading sheets…</div>
        )}
      </DialogContent>
    </Dialog>
  );
}
