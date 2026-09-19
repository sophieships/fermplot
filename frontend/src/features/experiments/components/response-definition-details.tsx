'use client';

import { useState } from 'react';
import type { DesignCatalogUnit } from '@/lib/validation/experiment-design.schema';
import type { ResponseDefinition } from '@/lib/validation/experiment-responses.schema';
import { EVENT_SELECTION_LABELS, SOURCE_LABELS, specDraft } from '../lib/response-drafts';
import { ResponseSavedBindings } from './response-bindings-editor';

export function ResponseDefinitionDetails({
  experimentId,
  response,
  units,
}: {
  experimentId: string;
  response: ResponseDefinition;
  units: readonly DesignCatalogUnit[];
}) {
  const [open, setOpen] = useState(false);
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
            <dd>{SOURCE_LABELS[spec.input.source_kind]}</dd>
            <dt className="text-muted-foreground">Quality</dt>
            <dd>{spec.selection.quality.join(', ')}</dd>
            {spec.input.assay_method && (
              <>
                <dt className="text-muted-foreground">Assay method</dt>
                <dd>{spec.input.assay_method}</dd>
              </>
            )}
            <dt className="text-muted-foreground">Method</dt>
            <dd className="font-mono">{spec.calculation.method}</dd>
            {rate && (
              <>
                <dt className="text-muted-foreground">Rate fit</dt>
                <dd>{rate.fit === 'linear' ? 'Linear' : 'Natural-log linear'}</dd>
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
              {draft.acquisitionPolicy === 'unique'
                ? 'The single eligible acquisition'
                : 'Explicit per-run bindings'}
            </dd>
            {spec.calculation.method === 'event_value:v1' && (
              <>
                <dt className="text-muted-foreground">Event selection</dt>
                <dd>{EVENT_SELECTION_LABELS[spec.calculation.parameters.selection]}</dd>
                <dt className="text-muted-foreground">Tolerance</dt>
                <dd>{spec.calculation.parameters.tolerance_hours} h, inclusive</dd>
              </>
            )}
            <dt className="text-muted-foreground">Response ID</dt>
            <dd className="break-all font-mono">{response.id}</dd>
            <dt className="text-muted-foreground">Active spec ID</dt>
            <dd className="break-all font-mono">{response.active_spec.id}</dd>
            <dt className="text-muted-foreground">Spec digest</dt>
            <dd className="break-all font-mono">{response.active_spec.spec_digest}</dd>
          </dl>
          {(
            [
              ['acquisition', draft.acquisitionBindings],
              ['phase', draft.phaseBindings],
              ['event', draft.eventBindings],
            ] as const
          )
            .filter(([, bindings]) => bindings.length)
            .map(([kind, bindings]) => (
              <div key={kind}>
                <p className="mb-1 font-medium">Saved {kind} bindings</p>
                <ResponseSavedBindings
                  experimentId={experimentId}
                  kind={kind}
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
