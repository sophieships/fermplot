import { describe, expect, it } from 'vitest';
import type { ScalarResponseDefinition as ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { compareDecimal } from '@/lib/compare-decimal';
import {
  type ScientificSpecV1,
  ScientificSpecV1Schema,
} from '@/lib/validation/experiment-responses.schema';
import { moveDraft, prepareResponses, responseDraft } from '../lib/response-drafts';
import { buildSpec, specDraft } from '../lib/response-spec-drafts';

const metric = 'aaaaaaaa-1111-4222-8333-444444444444';
const unit = 'bbbbbbbb-1111-4222-8333-444444444444';
const run = 'cccccccc-1111-4222-8333-444444444444';
const instance = 'dddddddd-1111-4222-8333-444444444444';

function spec(overrides: Partial<ScientificSpecV1> = {}): ScientificSpecV1 {
  return {
    schema_version: 1,
    input: {
      metric_id: metric,
      source_kind: 'measurements',
      acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
      assay_method: null,
    },
    selection: {
      window: { kind: 'all' },
      quality: ['good'],
      missing_policy: 'no_result_with_reason',
    },
    calculation: { method: 'max:v1', parameters: {} },
    output: { unit_id: unit, dimensionless: false },
    ...overrides,
  };
}

function definition(overrides: Partial<ResponseDefinition> = {}): ResponseDefinition {
  return {
    id: 'eeeeeeee-1111-4222-8333-444444444444',
    label: 'Peak titer',
    position: 1,
    objective: 'target',
    target_value: '2.50',
    range_low: null,
    range_high: null,
    is_primary: true,
    analysis_scale: 'raw',
    quantity: null,
    retired_at: null,
    active_spec: {
      id: 'ffffffff-1111-4222-8333-444444444444',
      version: 2,
      spec: spec(),
      choices: [],
      spec_digest: 'a'.repeat(64),
      method: 'max:v1',
      metric_id: metric,
      output_unit_id: unit,
      output_dimensionless: false,
      created_at: '2026-09-05T00:00:00Z',
    },
    ...overrides,
  };
}

describe('scientific spec schema', () => {
  it('accepts a representative effective spec for each method', () => {
    const specs: ScientificSpecV1[] = [
      spec(),
      spec({ calculation: { method: 'min:v1', parameters: {} } }),
      spec({
        calculation: { method: 'sample_mean:v1', parameters: {} },
        selection: {
          window: { kind: 'interval', start_hours: 0, end_hours: 72 },
          quality: ['good', 'suspect'],
          missing_policy: 'no_result_with_reason',
        },
      }),
      spec({
        calculation: { method: 'last:v1', parameters: {} },
        selection: {
          window: {
            kind: 'phase',
            phase: { policy: 'unique_phase_type:v1', phase_type: 'production' },
          },
          quality: ['good'],
          missing_policy: 'no_result_with_reason',
        },
        input: {
          metric_id: metric,
          source_kind: 'assay_results',
          acquisition_selection: {
            policy: 'explicit_per_run:v1',
            bindings: [{ run_id: run, acquisition_id: instance }],
          },
          assay_method: 'HPLC',
        },
        output: { unit_id: null, dimensionless: true },
      }),
      spec({
        calculation: {
          method: 'event_value:v1',
          parameters: { selection: 'exact', tolerance_hours: 0 },
        },
        selection: {
          window: {
            kind: 'event',
            event: {
              policy: 'explicit_per_run:v1',
              bindings: [{ run_id: run, event_id: instance }],
            },
          },
          quality: ['good'],
          missing_policy: 'no_result_with_reason',
        },
      }),
    ];
    for (const candidate of specs)
      expect(ScientificSpecV1Schema.parse(candidate)).toEqual(candidate);
  });

  it('rejects what the server would never have stored', () => {
    const rejected: unknown[] = [
      { ...spec(), extra: true },
      spec({
        selection: {
          window: { kind: 'all' },
          quality: ['suspect'],
          missing_policy: 'no_result_with_reason',
        },
      }),
      { ...spec(), selection: { ...spec().selection, quality: ['good', 'bad'] } },
      spec({
        calculation: {
          method: 'event_value:v1',
          parameters: { selection: 'nearest', tolerance_hours: 0 },
        },
      }),
      spec({
        selection: {
          window: { kind: 'interval', start_hours: 5, end_hours: 1 },
          quality: ['good'],
          missing_policy: 'no_result_with_reason',
        },
      }),
      spec({ output: { unit_id: null, dimensionless: false } }),
      spec({ input: { ...spec().input, assay_method: 'HPLC' } }),
    ];
    for (const candidate of rejected)
      expect(ScientificSpecV1Schema.safeParse(candidate).success).toBe(false);
  });
});

const reason = { change_reason: 'correction' as const, change_reason_note: '' };

describe('response drafts', () => {
  it('round-trips a stored event-kind window through the form draft unchanged', () => {
    const stored = spec({
      calculation: {
        method: 'event_value:v1',
        parameters: { selection: 'prior', tolerance_hours: 1.5 },
      },
      selection: {
        window: {
          kind: 'event',
          event: { policy: 'unique_event_kind:v1', event_kind: 'induction' },
        },
        quality: ['good', 'suspect'],
        missing_policy: 'no_result_with_reason',
      },
    });
    const built = buildSpec(specDraft(stored));
    expect(built).toEqual({ ok: true, spec: stored });
  });

  it('sends only changed context fields and no spec for a context-only edit', () => {
    const original = definition();
    const draft = {
      ...responseDraft(original),
      objective: 'descriptive' as const,
      targetValue: '',
    };
    expect(prepareResponses([draft], [], [], [], undefined, reason)).toEqual({
      ok: true,
      body: {
        responses: [{ id: original.id, objective: 'descriptive', target_value: null }],
        change_reason: 'correction',
      },
      labels: ['Peak titer'],
    });
    expect(prepareResponses([draft], [])).toEqual({
      ok: false,
      errors: ['Select a change reason.'],
    });
  });

  it('sends the whole effective spec when any numerical part changes', () => {
    const original = definition();
    const draft = responseDraft(original);
    draft.spec = { ...draft.spec, includeSuspect: true };
    const prepared = prepareResponses([draft], [], [], [], undefined, reason);
    expect(prepared).toMatchObject({
      ok: true,
      body: {
        responses: [
          {
            id: original.id,
            spec: {
              selection: { quality: ['good', 'suspect'] },
              calculation: { method: 'max:v1' },
            },
          },
        ],
        change_reason: 'correction',
      },
    });
    expect(
      new Set(Object.keys((prepared as { body: { responses: object[] } }).body.responses[0]))
    ).toEqual(new Set(['id', 'spec']));
  });

  it('refuses a new dimensionless output but keeps a saved one editable', () => {
    const row = responseDraft();
    row.label = 'Ratio';
    row.isPrimary = true;
    row.spec = { ...specDraft(spec()), outputChoice: 'dimensionless' };
    expect(prepareResponses([row], [])).toEqual({
      ok: false,
      errors: ['Ratio: No approved plan covers a dimensionless value. Choose a unit.'],
    });
    const saved = definition();
    saved.active_spec = {
      ...saved.active_spec,
      spec: spec({ output: { unit_id: null, dimensionless: true } }),
      output_unit_id: null,
      output_dimensionless: true,
    };
    const edit = responseDraft(saved);
    edit.label = 'Renamed ratio';
    const prepared = prepareResponses([edit], [], [], [], undefined, reason);
    expect(prepared.ok).toBe(true);
    if (prepared.ok) expect(prepared.body?.responses[0]).not.toHaveProperty('spec');
  });

  it('keeps exactly one primary and renumbers a reorder as one batch', () => {
    const first = definition();
    const second = definition({
      id: 'e2e2e2e2-1111-4222-8333-444444444444',
      label: 'Final pH',
      position: 2,
      is_primary: false,
      objective: 'descriptive',
      target_value: null,
    });
    const moved = moveDraft([responseDraft(first), responseDraft(second)], second.id, -1);
    expect(moved.map((row) => [row.label, row.position])).toEqual([
      ['Final pH', '1'],
      ['Peak titer', '2'],
    ]);
    const prepared = prepareResponses(moved, [], [], [], undefined, reason);
    expect(prepared).toMatchObject({
      body: {
        responses: [
          { id: second.id, position: 1 },
          { id: first.id, position: 2 },
        ],
        change_reason: 'correction',
      },
    });
    const twoPrimaries = moved.map((row) => ({ ...row, isPrimary: true }));
    expect(prepareResponses(twoPrimaries, [])).toMatchObject({
      ok: false,
      errors: ['Only one response can be primary.'],
    });
    const none = moved.map((row) => ({ ...row, isPrimary: false }));
    expect(prepareResponses(none, [])).toMatchObject({
      ok: false,
      errors: ['Choose exactly one primary response.'],
    });
  });

  it('validates objective values as exact decimals and orders ranges without float rounding', () => {
    expect(compareDecimal('0.1', '0.10')).toBe(0);
    expect(compareDecimal('9007199254740993', '9007199254740992')).toBe(1);
    expect(compareDecimal('-1e2', '5')).toBe(-1);
    expect(compareDecimal('-1.5', '-1.25')).toBe(-1);
    expect(compareDecimal('-0.0', '0')).toBe(0);
    expect(compareDecimal('39.9996', '1e999999999')).toBe(-1);
    expect(compareDecimal('1e9007199254740993', '5e9007199254740992')).toBe(1);
    expect(compareDecimal('39.9996', '1e-999999999')).toBe(1);
    const original = definition();
    const range = {
      ...responseDraft(original),
      objective: 'within_range' as const,
      targetValue: '',
      rangeLow: '2.5',
      rangeHigh: '2.49',
    };
    expect(prepareResponses([range], [])).toMatchObject({
      ok: false,
      errors: ['Peak titer: the range low must not exceed the high.'],
    });
    const bad = { ...responseDraft(original), targetValue: '1e100' };
    expect(prepareResponses([bad], []).ok).toBe(false);
    const retired = { ...responseDraft(original), retire: true };
    expect(prepareResponses([retired], [], [], [], undefined, reason)).toEqual({
      ok: true,
      body: {
        responses: [{ id: original.id, retire: true }],
        change_reason: 'correction',
      },
      labels: ['Peak titer'],
    });
  });

  it('caps active responses and counts untouched active rows toward the limit', () => {
    const untouched = Array.from({ length: 12 }, (_, index) =>
      definition({
        id: `${String(index).padStart(8, '0')}-1111-4222-8333-444444444444`,
        label: `R${index}`,
        position: index + 1,
        is_primary: index === 0,
        objective: 'descriptive',
        target_value: null,
      })
    );
    const fresh = {
      ...responseDraft(undefined, 13),
      label: 'One more',
      spec: { ...specDraft(spec()), metricId: metric, outputChoice: unit },
    };
    expect(prepareResponses([fresh], untouched)).toMatchObject({
      ok: false,
      errors: ['At most 12 responses can be active.'],
    });
  });
});

describe('reviewed rate specifications', () => {
  const rateSpec: ScientificSpecV1 = spec({
    calculation: {
      method: 'rate:v1',
      parameters: { fit: 'linear', input_basis: { unit_id: unit, dimensionless: false } },
    },
    output: { unit_id: instance, dimensionless: false },
  });
  const choice = {
    approval: {
      ...rateSpec.calculation.parameters,
      fit: 'linear' as const,
      input_basis: { unit_id: unit, dimensionless: false },
      output_unit_id: instance,
      rationale: 'Reviewed numerator per native hour.',
    },
    relation: { output_unit_id: instance, numerator_unit_id: unit },
  };

  it('round trips rate basis and result independently and keeps legacy specs unchanged', () => {
    expect(buildSpec(specDraft(rateSpec))).toEqual({ ok: true, spec: rateSpec });
    expect(buildSpec(specDraft(spec()))).toEqual({ ok: true, spec: spec() });
    expect(
      ScientificSpecV1Schema.safeParse({
        ...rateSpec,
        output: { unit_id: null, dimensionless: true },
      }).success
    ).toBe(false);
    expect(
      ScientificSpecV1Schema.safeParse({
        ...rateSpec,
        calculation: { method: 'rate:v1', parameters: { fit: 'linear' } },
      }).success
    ).toBe(false);
    expect(
      ScientificSpecV1Schema.safeParse({
        ...rateSpec,
        calculation: { method: 'rate:v1', parameters: { ...choice.approval, unexpected: true } },
      }).success
    ).toBe(false);
    const event = { kind: 'event', event: { policy: 'unique_event_kind:v1', event_kind: 'feed' } };
    expect(
      ScientificSpecV1Schema.safeParse({
        ...rateSpec,
        selection: { ...rateSpec.selection, window: event },
      }).success
    ).toBe(false);
  });

  it('requires the exact active tuple for new rate specs but permits unchanged saved definitions', () => {
    const row = responseDraft();
    row.label = 'Titer rate';
    row.isPrimary = true;
    row.spec = specDraft(rateSpec);
    expect(prepareResponses([row], []).ok).toBe(false);
    const metrics = [{ id: metric, code: 'titer', display_name: 'Titer', rate_choices: [choice] }];
    expect(prepareResponses([row], [], metrics).ok).toBe(true);
    expect(
      prepareResponses([{ ...row, spec: { ...row.spec, rateFit: 'log_linear' } }], [], metrics).ok
    ).toBe(false);
    const saved = definition();
    saved.active_spec = {
      ...saved.active_spec,
      spec: rateSpec,
      method: 'rate:v1',
      output_unit_id: instance,
    };
    const edit = responseDraft(saved);
    edit.label = 'Renamed rate';
    const prepared = prepareResponses([edit], [], [], [], undefined, reason);
    expect(prepared.ok).toBe(true);
    if (prepared.ok) expect(prepared.body?.responses[0]).not.toHaveProperty('spec');
    edit.spec.startHours = '1';
    edit.spec.endHours = '3';
    edit.spec.windowKind = 'interval';
    expect(prepareResponses([edit], []).ok).toBe(false);
  });
});
