import { Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { humanizeCode } from '@/lib/status';
import {
  CLOSURE_ELEMENTS,
  CLOSURE_GASES,
  type ClosureCatalog,
  type ClosureDraft,
  type ClosureEntryDraft,
  closureEntryMeasured,
  closureEntryMetric,
  closureEntryMetricIds,
  closureSpeciesName,
  ENTRY_SORTS,
  newClosureEntry,
} from '../lib/closure-drafts';
import { designSelectClass } from '../lib/design-utils';
import { BalanceRoleField } from './balance-role-field';

export function ClosureSpecFields({
  experimentId,
  id,
  draft,
  catalog,
  disabled,
  roleErrors,
  onChange,
}: {
  experimentId: string;
  id: string;
  draft: ClosureDraft;
  catalog: ClosureCatalog;
  disabled: boolean;
  roleErrors: readonly { role: string; message: string }[];
  onChange: (draft: ClosureDraft) => void;
}) {
  const errorsFor = (key: string) =>
    roleErrors.filter(({ role }) => role === key).map(({ message }) => message);
  const updateEntry = (index: number, entry: ClosureEntryDraft) =>
    onChange({
      ...draft,
      entries: draft.entries.map((current, i) => (i === index ? entry : current)),
    });

  return (
    <section className="space-y-3" aria-labelledby={`${id}-closure`}>
      <h3 id={`${id}-closure`} className="text-sm font-medium">
        Closure
      </h3>
      <div className="max-w-sm">
        <Label htmlFor={`${id}-element`}>Element</Label>
        <select
          id={`${id}-element`}
          className={designSelectClass}
          aria-required="true"
          value={draft.element ?? ''}
          disabled={disabled}
          onChange={(event) =>
            onChange({
              ...draft,
              element: CLOSURE_ELEMENTS.find((element) => element === event.target.value) ?? null,
            })
          }
        >
          <option value="">Choose an element</option>
          {CLOSURE_ELEMENTS.map((element) => (
            <option key={element} value={element}>
              {humanizeCode(element)}
            </option>
          ))}
        </select>
      </div>
      {draft.entries.map((entry, index) => {
        const entryId = `${id}-entry-${entry.id}`;
        const entryKey = `species.${index}`;
        const ids = closureEntryMetricIds(entry);
        const code = closureEntryMetric(ids, catalog)?.species;
        const name = code ? closureSpeciesName(code, catalog) : undefined;
        const notCountable =
          code && catalog.species.has(code) && !catalog.species.get(code)?.formula;
        return (
          <fieldset
            key={entry.id}
            disabled={disabled}
            className="min-w-0 space-y-3 rounded-md border p-3"
          >
            <legend className="px-1 text-sm font-medium">{name ?? `Entry ${index + 1}`}</legend>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                onChange({ ...draft, entries: draft.entries.filter(({ id }) => id !== entry.id) })
              }
            >
              Remove entry
            </Button>
            {notCountable && (
              <p role="alert" className="text-destructive text-sm">
                Not countable ·{' '}
                <Link
                  className="underline"
                  to="/data-library/metrics"
                  search={{ tab: 'species', species: code }}
                  target="_blank"
                >
                  {name} in the species catalog
                </Link>
              </p>
            )}
            {!closureEntryMeasured(entry) && (
              <div className="max-w-sm">
                <Label htmlFor={`${entryId}-sort`}>Entry sort</Label>
                <select
                  id={`${entryId}-sort`}
                  className={designSelectClass}
                  aria-required="true"
                  value={entry.sort ?? ''}
                  onChange={(event) =>
                    updateEntry(index, {
                      ...entry,
                      sort: ENTRY_SORTS.find((sort) => sort === event.target.value) ?? null,
                    })
                  }
                >
                  <option value="">Choose an entry sort</option>
                  {ENTRY_SORTS.map((value) => (
                    <option
                      key={value}
                      value={value}
                      disabled={code === 'carbon_dioxide' && value === 'unassayed'}
                    >
                      {humanizeCode(value)}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              {catalog.entryRoles.map((role) => {
                const input = entry.inputs[role.role];
                const peers = Object.entries(entry.inputs)
                  .filter(([key]) => key !== role.role)
                  .map(([, value]) => value.metricId);
                const species = closureEntryMetric(peers, catalog)?.species ?? undefined;
                return (
                  <BalanceRoleField
                    key={role.role}
                    experimentId={experimentId}
                    id={`${entryId}-${role.role}`}
                    option={role}
                    input={input}
                    metric={catalog.metrics.find(({ id }) => id === input?.metricId)}
                    species={species}
                    disabled={disabled}
                    filterPending={
                      (!species &&
                        peers.some((id) => !catalog.metrics.some((metric) => metric.id === id))) ||
                      (code === 'carbon_dioxide' && role.role === 'delivered' && !input)
                    }
                    errors={errorsFor(`${entryKey}.${role.role}`)}
                    onChange={(input) => {
                      const inputs = { ...entry.inputs };
                      if (input) inputs[role.role] = input;
                      else delete inputs[role.role];
                      const next = { ...entry, inputs };
                      updateEntry(
                        index,
                        closureEntryMeasured(next) ? { ...next, sort: null } : next
                      );
                    }}
                  />
                );
              })}
            </div>
            {errorsFor(entryKey).map((error) => (
              <p key={error} role="alert" className="text-destructive text-sm">
                {error}
              </p>
            ))}
          </fieldset>
        );
      })}
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => onChange({ ...draft, entries: [...draft.entries, newClosureEntry()] })}
      >
        Add species entry
      </Button>
      {!draft.gas && (
        <div className="flex flex-wrap gap-3">
          {CLOSURE_GASES.map((gas) => (
            <label key={gas} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={draft.absentGases.includes(gas)}
                disabled={disabled}
                onChange={(event) =>
                  onChange({
                    ...draft,
                    absentGases: event.target.checked
                      ? [...draft.absentGases, gas]
                      : draft.absentGases.filter((code) => gas !== code),
                  })
                }
              />
              {humanizeCode(gas)} absent
            </label>
          ))}
        </div>
      )}
      <p className="text-muted-foreground text-xs">
        A run with a continuous liquid outflow (chemostat, perfusion, cell bleed) is not closed.
      </p>
    </section>
  );
}
