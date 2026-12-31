import {
  type Condition,
  experimentDesignAPI,
  type PlannedUnit,
} from '@/lib/api/endpoints/experiment-design';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { type DraftFields, runSetupsAPI, type SetupPreview } from '@/lib/api/endpoints/run-setups';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { experimentEtag } from '@/lib/api/entity-tag';
import { ConditionDecimalSchema } from '@/lib/validation/experiment-design.schema';
import { plannedUnits } from './planned-units';
import { cellError, columns, readFields, type SetupRow, setupRow } from './setup-rows';

export async function choices(ids: readonly string[], signal: AbortSignal) {
  const [train, templates, vessels, seed, first] = await Promise.all([
    runsAPI.seedTrain(),
    runSetupsAPI.templates(signal),
    runSetupsAPI.vessels(signal),
    Promise.all(ids.map((id) => runSetupsAPI.preview(id, signal))),
    experimentsAPI.list({ status: ['active', 'planned'], limit: 200 }, { signal }),
  ]);
  const experiments = first.experiments;
  while (experiments.length < first.total) {
    const page = await experimentsAPI.list(
      { status: ['active', 'planned'], limit: 200, offset: experiments.length },
      { signal }
    );
    experiments.push(...page.experiments);
  }
  return { runs: train.runs, templates, vessels, seed, experiments };
}

export async function readDesign(id: string, signal: AbortSignal) {
  const [experiment, { units, etag }, catalog, factors] = await Promise.all([
    experimentsAPI.get(id, { signal }),
    plannedUnits(id, signal),
    experimentDesignAPI.catalogUnits({ signal }),
    experimentDesignAPI.factors(id, { limit: 200 }, { signal }),
  ]);
  const cells: Condition[] = [];
  const changed = 'The experiment changed. Reload the design.';
  if (experimentEtag(experiment) !== etag || factors.etag !== etag) throw new Error(changed);
  let more = true;
  while (more) {
    const page = await experimentDesignAPI.conditions(
      id,
      { kind: 'planned', offset: cells.length, limit: 200 },
      { signal }
    );
    if (page.etag !== etag) throw new Error(changed);
    cells.push(...page.data.assignments);
    more = cells.length < page.data.total;
  }
  const active = new Map(factors.data.factors.map((f) => [f.id, f.active_version]));
  const symbols = new Map(catalog.map((u) => [u.id, u.symbol]));
  return {
    experiment,
    units,
    cells: cells
      .filter((c) => active.has(c.factor_id))
      .map((c) => ({
        ...c,
        symbol: symbols.get(c.factor_version.unit_id ?? '') ?? '',
        current: active.get(c.factor_id)?.id === c.factor_version.id,
      })),
  };
}

export type Design = Awaited<ReturnType<typeof readDesign>>;
export type Choices = Awaited<ReturnType<typeof choices>>;
type Cell = Design['cells'][number];

export const unitLabel = (u: PlannedUnit) => u.label || 'Unit at position ' + u.position;
export const available = (unit: PlannedUnit) =>
  !unit.current_run_id &&
  (!unit.confirmation_status || unit.confirmation_status === 'awaiting_run');

export function settings(source?: SetupPreview) {
  const fields = source?.setup.fields;
  const row: SetupRow = fields
    ? setupRow(fields)
    : { temperature_c: '', ph: '', agitation_rpm: '', medium: '', strain: '' };
  return {
    source,
    vessel: source?.vessel_id ?? '',
    feeds: fields?.planned_feeds ?? '',
    times: fields?.planned_sampling_times ?? '',
    row,
  };
}

export function destination(unit: PlannedUnit, copy = !available(unit)) {
  const edits: Record<string, string> = {};
  return {
    unit,
    copy,
    label: ('Copy of ' + unitLabel(unit)).slice(0, 120),
    edits,
  };
}

export function draft(unit: PlannedUnit, index: number, source?: SetupPreview) {
  const prefix = source?.name.replace(/ [0-9]+$/, '') ?? unitLabel(unit);
  const number = String(BigInt(source?.next_number ?? 1) + BigInt(index)).padStart(2, '0');
  return { ...settings(source), ...destination(unit), name: prefix + ' ' + number };
}
export type Draft = ReturnType<typeof draft>;

function fieldFor({ factor_version: factor, symbol }: Cell) {
  const name = factor.name.toLowerCase().replace(/[ _-]/g, '');
  if (name === 'ph' && factor.kind === 'numeric' && (!symbol || symbol === 'pH')) return 'ph';
  if (
    ['temperature', 'temperaturec', 'temperature(°c)', 'temp'].includes(name) &&
    ['°C', 'degC', 'C'].includes(symbol)
  )
    return 'temperature_c';
  if (
    ['agitation', 'agitationrpm', 'agitation(rpm)', 'stirrerspeed'].includes(name) &&
    symbol.toLowerCase() === 'rpm'
  )
    return 'agitation_rpm';
  if ((name === 'strain' || name === 'medium') && factor.kind === 'categorical') return name;
  if (['feed', 'feeds', 'plannedfeeds', 'feedrate'].includes(name)) return 'planned_feeds';
  return undefined;
}

export function resolve(d: Draft, design: Design) {
  const fields = d.source?.setup.fields;
  const row = { ...d.row };
  let feeds = d.feeds;
  const fixed: string[] = [];
  let error = '';
  const plan = design.cells
    .filter((c) => c.unit_id === d.unit.id)
    .map((cell) => {
      const factor = cell.factor_version;
      const value = d.edits[cell.factor_id] ?? cell.value_numeric ?? cell.value_categorical ?? '';
      const display = [value, cell.symbol].filter(Boolean).join(' ');
      const key = fieldFor(cell);
      if (d.copy && !cell.current)
        error = 'Update the original unit to the current factor version before copying.';
      if (factor.kind === 'numeric' && !ConditionDecimalSchema.safeParse(value).success)
        error = 'Enter a valid decimal for ' + factor.name + '.';
      if (key === 'strain' && !d.source?.setup.organism_code)
        error = 'Choose source settings with an organism for the planned strain.';
      if (key) {
        if (fixed.includes(key))
          error = 'Multiple factors match the same setting. Review the design.';
        fixed.push(key);
        if (key === 'planned_feeds') feeds = display;
        else row[key] = value;
      }
      const prefix = factor.name + ' = ';
      const prior = d.source?.setup.design_conditions
        .find((text) => text.startsWith(prefix))
        ?.slice(prefix.length);
      const copied = key ? fields?.[key] : undefined;
      return {
        cell,
        value,
        display,
        copied:
          copied == null
            ? (prior ?? '—')
            : [copied, key === 'planned_feeds' ? '' : cell.symbol].join(' '),
      };
    });
  if (!d.name.trim() || d.name.trim().length > 255) error = 'Enter a run name of 1–255 characters.';
  if (d.copy && !d.label.trim()) error = 'Name the new unit.';
  for (const [key, label] of columns) {
    const issue = cellError(key, row);
    if (issue) error = label + ' · ' + issue;
  }
  const payload: DraftFields = {
    ...readFields(row, fields?.tags ?? [], feeds, d.times),
    name: d.name.trim(),
    assignment: {
      source: d.source?.source,
      unit_id: d.unit.id,
      vessel_id: d.vessel || null,
      ...(d.copy
        ? {
            copy_label: d.label.trim(),
            values: plan.map(({ cell, value }) => ({
              kind: 'planned' as const,
              unit_id: cell.unit_id,
              factor_id: cell.factor_id,
              ...(cell.value_numeric != null
                ? { value_numeric: value.trim() }
                : { value_categorical: value }),
            })),
          }
        : {}),
    },
  };
  return { plan, fixed, error, payload };
}
