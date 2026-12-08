'use client';

import { useState } from 'react';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import {
  balanceRoleLabel,
  closureEntryMetric,
  closureSpeciesName,
} from '@/lib/balance-role-labels';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { humanizeCode } from '@/lib/status';
import type { ClosureCatalog } from '../lib/closure-drafts';
import { DENSITY_FORM_LABELS, MASS_VOLUME_LABELS } from '../lib/mass-closure-drafts';
import { rateFitLabel, SOURCE_LABELS, specDraft } from '../lib/response-spec-drafts';
import { EVENT_SELECTION_LABELS } from '../lib/response-window-drafts';
import { ResponseSavedBindings } from './response-bindings-editor';

export function ResponseDefinitionDetails({
  experimentId,
  response,
  units,
  metricName,
  closureCatalog,
}: {
  experimentId: string;
  response: ResponseDefinition;
  units: readonly DesignCatalogUnit[];
  metricName: (id: string) => string;
  closureCatalog: ClosureCatalog;
}) {
  const [open, setOpen] = useState(false);
  if ('inputs' in response.active_spec) {
    const { calculation, inputs, species } = response.active_spec.spec;
    const mass = calculation.method === 'mass_closure:v1' ? calculation.parameters : null;
    const density = mass?.density;
    const speciesNames = species?.map(({ inputs }) => {
      const code = closureEntryMetric(
        Object.values(inputs).map(({ metric_id }) => metric_id),
        closureCatalog
      )?.species;
      return code ? closureSpeciesName(code, closureCatalog) : undefined;
    });
    return (
      <details className="mt-2 text-xs">
        <summary className="cursor-pointer">Definition details</summary>
        {calculation.method === 'closure:v1' && (
          <p className="mt-2">Element · {humanizeCode(calculation.parameters.element)}</p>
        )}
        {mass && (
          <ul className="mt-2">
            <li>
              Volume source ·{' '}
              {mass.volume_source === 'measured' || mass.volume_source === 'weight_over_density'
                ? MASS_VOLUME_LABELS[mass.volume_source]
                : humanizeCode(mass.volume_source)}
            </li>
            {mass.tare_g != null && <li>Tare · {mass.tare_g} g</li>}
            {mass.volume_reading && <li>Reading · {humanizeCode(mass.volume_reading)}</li>}
            {(density || inputs.density) && (
              <li>
                Density ·{' '}
                {density
                  ? 'constant' in density
                    ? `${DENSITY_FORM_LABELS.constant} · ${density.constant} g/L · ${density.source}`
                    : `${DENSITY_FORM_LABELS.value} · ${density.g_per_l} g/L · ${density.window.start_hours}–${density.window.end_hours} h`
                  : DENSITY_FORM_LABELS.series}
              </li>
            )}
          </ul>
        )}
        <ul className="mt-2">
          {response.active_spec.inputs.map((input) => (
            <li key={input.input_key}>
              {balanceRoleLabel(input.input_key, speciesNames)} · {metricName(input.metric_id)}
            </li>
          ))}
        </ul>
      </details>
    );
  }
  const spec = response.active_spec.spec;
  const draft = specDraft(spec);
  const rate = spec.calculation.method === 'rate:v1' ? spec.calculation.parameters : null;
  return (
    <details className="mt-2 text-xs" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer">Definition details</summary>
      {open && (
        <div className="mt-2 space-y-3">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 break-words">
            <dt className="text-muted-foreground">Source</dt>
            <dd>
              {Object.hasOwn(SOURCE_LABELS, spec.input.source_kind)
                ? SOURCE_LABELS[spec.input.source_kind]
                : 'Unknown source'}
            </dd>
            <dt className="text-muted-foreground">Quality</dt>
            <dd>{spec.selection.quality.join(', ')}</dd>
            {spec.input.source_kind === 'assay_results' && spec.input.assay_method && (
              <>
                <dt className="text-muted-foreground">Assay method</dt>
                <dd>{spec.input.assay_method}</dd>
              </>
            )}
            <dt className="text-muted-foreground">Method</dt>
            <dd className="font-mono">
              {Object.hasOwn(METHOD_LABELS, spec.calculation.method)
                ? spec.calculation.method
                : 'Unknown method'}
            </dd>
            {rate && (
              <>
                <dt className="text-muted-foreground">Rate fit</dt>
                <dd>{rateFitLabel(rate.fit)}</dd>
                <dt className="text-muted-foreground">Input basis</dt>
                <dd>
                  {rate.input_basis.dimensionless
                    ? 'Dimensionless'
                    : (units.find((unit) => unit.id === rate.input_basis.unit_id)?.symbol ??
                      rate.input_basis.unit_id)}
                </dd>
                <dt className="text-muted-foreground">Output unit</dt>
                <dd>
                  {units.find((unit) => unit.id === spec.output.unit_id)?.symbol ??
                    spec.output.unit_id}
                </dd>
              </>
            )}
            <dt className="text-muted-foreground">Acquisition</dt>
            <dd>
              {spec.input.acquisition_selection.policy === 'unique_eligible_acquisition:v1'
                ? 'The single eligible acquisition'
                : spec.input.acquisition_selection.policy === 'explicit_per_run:v1'
                  ? 'Explicit per-run bindings'
                  : 'Unknown acquisition selector'}
            </dd>
            {spec.calculation.method === 'event_value:v1' && (
              <>
                <dt className="text-muted-foreground">Event selection</dt>
                <dd>
                  {Object.hasOwn(EVENT_SELECTION_LABELS, spec.calculation.parameters.selection)
                    ? EVENT_SELECTION_LABELS[spec.calculation.parameters.selection]
                    : 'Unknown event selection'}
                </dd>
                <dt className="text-muted-foreground">Tolerance</dt>
                <dd>{spec.calculation.parameters.tolerance_hours} h, inclusive</dd>
              </>
            )}
            <dt className="text-muted-foreground">Response ID</dt>
            <dd className="break-all font-mono">{response.id}</dd>
            <dt className="text-muted-foreground">Active spec ID</dt>
            <dd className="break-all font-mono">{response.active_spec.id}</dd>
          </dl>
          {(
            [
              ['acquisition', draft.acquisitionBindings],
              ['phase', draft.phaseBindings],
              ['event', draft.event.bindings],
              ['start event', draft.startEvent.bindings],
              ['end event', draft.endEvent.bindings],
            ] as const
          )
            .filter(([, bindings]) => bindings.length)
            .map(([kind, bindings]) => (
              <div key={kind}>
                <p className="mb-1 font-medium">Saved {kind} bindings</p>
                <ResponseSavedBindings
                  experimentId={experimentId}
                  kind={kind === 'start event' || kind === 'end event' ? 'event' : kind}
                  sourceKind={draft.sourceKind}
                  bindings={bindings}
                  disabled={false}
                />
              </div>
            ))}
        </div>
      )}
    </details>
  );
}
