import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDebounce } from 'use-debounce';
import { PickerList } from '@/components/picker-list';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import { DialogFooter } from '@/components/ui/dialog';
import { type DeclaredSolution, runSolutionsAPI } from '@/lib/api/endpoints/run-solutions';
import { type RunListItem, runsAPI } from '@/lib/api/endpoints/runs';
import { getApiErrorMessage } from '@/lib/error-utils';
import { RunStatus } from '@/lib/run-status';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { SolutionForm } from './solution-form';
import type { StockSolution } from './solution-line-fields';

const PAGE_SIZE = 50;

function copyOrder(
  selected: DeclaredSolution[],
  targetId: (sourceId: string) => string | undefined
) {
  const pending = new Map(selected.map((solution) => [solution.id, solution]));
  const ordered: DeclaredSolution[] = [];
  function visit(id: string) {
    const solution = pending.get(id);
    if (!solution) return;
    pending.delete(id);
    for (const line of solution.declaration.lines) {
      if (line.kind === 'solution' && !targetId(line.solution_id)) visit(line.solution_id);
    }
    ordered.push(solution);
  }
  for (const { id } of selected) visit(id);
  return ordered;
}

type CopyBatch = {
  pending: DeclaredSolution[];
  names: ReadonlyMap<string, string>;
  saved: ReadonlyMap<string, StockSolution>;
};

export function SolutionCopy({
  runId,
  solutions,
  onClose,
}: {
  runId: string;
  solutions: readonly DeclaredSolution[];
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState('');
  const [term] = useDebounce(search.trim(), 250);
  const [offset, setOffset] = useState(0);
  const [sourceRun, setSourceRun] = useState<RunListItem | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [batch, setBatch] = useState<CopyBatch | null>(null);
  const runs = useQuery({
    queryKey: runKeys.solutionSourceRuns(scopeKey, term, offset),
    queryFn: ({ signal }) =>
      runsAPI.list(
        {
          search: term || undefined,
          limit: PAGE_SIZE,
          offset,
          sort: 'name',
          order: 'asc',
          status: Object.values(RunStatus),
        },
        { signal }
      ),
    enabled: !sourceRun && search.trim() === term,
  });
  const sourceId = sourceRun?.id ?? '';
  const source = useQuery({
    queryKey: runKeys.solutions(scopeKey, sourceId),
    queryFn: ({ signal }) => runSolutionsAPI.list(sourceId, { signal }),
    enabled: !!sourceRun && !batch,
  });
  const recipes = source.data?.solutions ?? [];
  const names =
    batch?.names ?? new Map(recipes.map(({ id, declaration }) => [id, declaration.name]));
  const targetNames = new Map(
    solutions.map(({ id, declaration }) => [declaration.name.toLowerCase(), id])
  );
  const targetId = (id: string) =>
    batch?.saved.get(id)?.id ?? targetNames.get(names.get(id)?.toLowerCase() ?? '');
  const next = batch?.pending[0];

  if (batch && next) {
    const { bottle, lines, ...fields } = next.declaration;
    const unresolvedStocks = new Map<string, string>();
    const declaration = {
      ...fields,
      bottle: bottle ? { resolution_g: bottle.resolution_g } : undefined,
      lines: lines.map((line) => {
        if (line.kind === 'species') return line;
        const id = targetId(line.solution_id);
        if (id) return { ...line, solution_id: id };
        unresolvedStocks.set(line.solution_id, names.get(line.solution_id) ?? 'missing stock');
        return line;
      }),
    };
    const stocks = new Map(
      [...batch.saved.values(), ...solutions].map((stock) => [stock.id, stock])
    );
    return (
      <SolutionForm
        key={next.id}
        runId={runId}
        existing={null}
        solutions={[...stocks.values()]}
        onClose={onClose}
        copy={{
          declaration,
          unresolvedStocks,
          onSaved: (id, saved) => {
            const pending = batch.pending.slice(1);
            if (!pending.length) onClose();
            else {
              const stocks = new Map(batch.saved);
              if (!targetId(next.id)) stocks.set(next.id, { id, declaration: saved });
              setBatch({ pending, names, saved: stocks });
            }
          },
        }}
      />
    );
  }

  const loadingRuns = search.trim() !== term || runs.isPending;
  const matches = loadingRuns ? [] : (runs.data?.runs ?? []).filter(({ id }) => id !== runId);
  const error = sourceRun ? source.error : runs.error;
  return (
    <div className="grid gap-4">
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {getApiErrorMessage(error)}
        </p>
      )}
      {sourceRun ? (
        <fieldset className="grid min-w-0 gap-1">
          <legend className="mb-2 text-sm font-medium">{sourceRun.name}</legend>
          {recipes.map(({ id, declaration }) => (
            <label key={id} className="flex min-h-8 items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={selected.includes(id)}
                onChange={(event) =>
                  setSelected(
                    event.target.checked
                      ? [...selected, id]
                      : selected.filter((entry) => entry !== id)
                  )
                }
              />
              <span className="wrap-anywhere">{declaration.name}</span>
            </label>
          ))}
          {source.isPending && (
            <p role="status" className="text-sm text-muted-foreground">
              Loading solutions…
            </p>
          )}
          {source.data && !recipes.length && (
            <p className="text-sm text-muted-foreground">No solutions declared.</p>
          )}
        </fieldset>
      ) : (
        <>
          <PickerList
            className="rounded-md border"
            searchLabel="Search source runs"
            placeholder="Search runs by name"
            search={{
              value: search,
              onChange: (value) => {
                setSearch(value);
                setOffset(0);
              },
            }}
            emptyLabel={
              loadingRuns ? 'Searching…' : error ? 'Runs unavailable.' : 'No matching runs.'
            }
            items={matches.map(({ id, name }) => ({ id, label: name }))}
            onSelect={(id) => setSourceRun(matches.find((run) => run.id === id) ?? null)}
          />
          {runs.data && !loadingRuns && (
            <TablePagination
              offset={offset}
              limit={PAGE_SIZE}
              total={runs.data.total}
              label="Source run pages"
              onOffsetChange={setOffset}
            />
          )}
        </>
      )}
      <DialogFooter>
        <Button
          variant="outline"
          onClick={() => {
            if (!sourceRun) onClose();
            else {
              setSourceRun(null);
              setSelected([]);
            }
          }}
        >
          {sourceRun ? 'Change source run' : 'Cancel'}
        </Button>
        {sourceRun && (
          <Button
            disabled={!!source.error || !selected.length}
            onClick={() =>
              setBatch({
                pending: copyOrder(
                  recipes.filter(({ id }) => selected.includes(id)),
                  targetId
                ),
                names,
                saved: new Map(),
              })
            }
          >
            Review selected solutions
          </Button>
        )}
      </DialogFooter>
    </div>
  );
}
