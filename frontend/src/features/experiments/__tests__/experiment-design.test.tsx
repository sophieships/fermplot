import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { APIError, NetworkError } from '@/lib/api/errors';
import {
  type Condition,
  ConditionDecimalSchema,
  type Factor,
  type PlannedUnit,
} from '@/lib/validation/experiment-design.schema';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import { ConditionDraftEditor } from '../components/condition-draft-editor';
import { DesignConditionsPanel } from '../components/design-conditions-panel';
import { DesignFactorsPanel } from '../components/design-factors-panel';
import { DesignUnitPaste } from '../components/design-unit-paste';
import { UnitDraftEditor } from '../components/unit-draft-editor';
import * as designDrafts from '../lib/design-drafts';
import {
  conditionDraft,
  factorDraft,
  prepareConditions,
  prepareFactors,
  prepareUnits,
  unitDraft,
} from '../lib/design-drafts';

vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: {
        factors: vi.fn(),
        catalogUnits: vi.fn(),
        save: vi.fn(),
        units: vi.fn(),
        conditions: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
const id = 'ffffffff-1111-4222-8333-444444444444';
const factor: Factor = {
  id,
  name: 'Temperature',
  kind: 'numeric',
  position: 1,
  retired_at: null,
  active_version: {
    id,
    version: 1,
    name: 'Temperature',
    kind: 'numeric',
    unit_id: null,
    dimensionless: true,
    levels: null,
  },
};
const plannedUnit: PlannedUnit = {
  id: 'aaaaaaaa-1111-4222-8333-444444444444',
  label: 'Selected unit',
  position: 1,
  current_run_id: null,
  sample_role: 'treatment',
  design_role: 'unspecified',
  replicate_kind: 'unspecified',
  block_label: null,
  replicate_group: null,
  placement: null,
  note: null,
  retired_at: null,
};
const snapshot = {
  data: { factors: [factor], total: 1, limit: 20, offset: 0 },
  etag: `"experiment:${id}:1"`,
};
const experiment: ExperimentDetail = experimentFixture({
  id,
});
beforeEach(() => {
  vi.clearAllMocks();
  for (const method of Object.values(experimentDesignAPI)) vi.mocked(method).mockReset();
  vi.mocked(experimentsAPI.get).mockReset();
  vi.mocked(experimentDesignAPI.factors).mockResolvedValue(snapshot);
  vi.mocked(experimentDesignAPI.catalogUnits).mockResolvedValue([]);
  vi.mocked(experimentsAPI.get).mockResolvedValue(experiment);
  vi.mocked(experimentDesignAPI.save).mockResolvedValue({
    receipt_id: id,
    idempotency_key: 'ui-test',
    status_code: 200,
    operation: 'experiment.factors.edit',
    committed_at: experiment.created_at,
    result: { kind: 'experiment', id, record_revision: '1', context_revision: '1' },
  });
});
it('shows a neutral label and disables editing for an unknown factor kind', async () => {
  const kind = 'ordinal' as Factor['kind'];
  const unsupported = { ...factor, kind, active_version: { ...factor.active_version, kind } };
  vi.mocked(experimentDesignAPI.factors).mockResolvedValueOnce({
    ...snapshot,
    data: { ...snapshot.data, factors: [unsupported] },
  });
  renderWithProviders(<DesignFactorsPanel experimentId={id} active readOnlyReason={null} />);

  const row = await screen.findByRole('row', { name: /Temperature/ });
  expect(within(row).getByText('Unknown factor type')).toBeInTheDocument();
  expect(within(row).getByRole('button', { name: 'Edit factor Temperature' })).toBeDisabled();
});
it('labels an unknown factor version without assuming its unit', async () => {
  const kind = 'ordinal' as Factor['active_version']['kind'];
  vi.mocked(experimentDesignAPI.factors).mockResolvedValueOnce({
    ...snapshot,
    data: {
      ...snapshot.data,
      factors: [{ ...factor, active_version: { ...factor.active_version, kind } }],
    },
  });
  renderWithProviders(<DesignFactorsPanel experimentId={id} active readOnlyReason={null} />);

  expect(await screen.findByText('Unknown factor type')).toBeInTheDocument();
});

it('shows a neutral condition editor state for an unknown factor kind', () => {
  const draft = conditionDraft({ ...factor, kind: 'ordinal' as Factor['kind'] }, 'planned', []);
  renderWithProviders(
    <ConditionDraftEditor draft={draft} kind="planned" units={[]} update={vi.fn()} />
  );

  expect(screen.getByText('Unknown factor type')).toBeInTheDocument();
  expect(screen.queryByLabelText(/Planned value/)).not.toBeInTheDocument();
});

it('shows the unknown stored unit choices instead of selecting the first known options', () => {
  const draft = unitDraft({
    ...plannedUnit,
    sample_role: 'reference',
    design_role: 'screening',
    replicate_kind: 'paired_batch',
  });
  renderWithProviders(
    <UnitDraftEditor draft={draft} index={0} update={vi.fn()} onRemove={vi.fn()} />
  );

  expect(screen.getByLabelText('Sample role')).toHaveDisplayValue('Unknown');
  expect(screen.getByLabelText('Design role')).toHaveDisplayValue('Unknown');
  expect(screen.getByLabelText('Replicate kind')).toHaveDisplayValue('Unknown');
  expect(screen.getByLabelText('Replicate kind')).toHaveValue('paired_batch');
});

it('requires explicit canonical choice and sample roles without inventing defaults', () => {
  const numeric = { ...factorDraft(), name: 'Feed', kind: 'numeric' };
  expect(prepareFactors([numeric]).ok).toBe(false);
  expect(prepareFactors([{ ...numeric, unitChoice: 'dimensionless' }]).ok).toBe(true);
  expect(prepareUnits([unitDraft()]).ok).toBe(false);
  expect(prepareUnits([{ ...unitDraft(), sample_role: 'control' }]).ok).toBe(true);
});
it('retains exact decimal strings and rejects non-finite or excessive precision', () => {
  expect(ConditionDecimalSchema.parse('9007199254740993.123456789012345678')).toBe(
    '9007199254740993.123456789012345678'
  );
  for (const value of ['NaN', 'Infinity', '1e100', '0.0000000000000000001'])
    expect(ConditionDecimalSchema.safeParse(value).success).toBe(false);
});
it('keeps missing, zero, planned and recorded values distinct and requires correction evidence', () => {
  expect(prepareConditions(id, 'planned', [conditionDraft(factor, 'planned', [])])).toMatchObject({
    body: null,
  });
  const planned = { ...conditionDraft(factor, 'planned', []), value: '0' };
  expect(prepareConditions(id, 'planned', [planned])).toMatchObject({
    body: { assignments: [{ kind: 'planned', value_numeric: '0' }] },
  });
  const recorded: Condition = {
    id,
    unit_id: id,
    factor_id: id,
    kind: 'recorded',
    value_numeric: '3',
    value_categorical: null,
    provenance: 'Lab note',
    reason: null,
    actor: 'Scientist',
    actor_principal_id: null,
    created_at: experiment.created_at,
    factor_version: factor.active_version,
  };
  const cleared = { ...conditionDraft(factor, 'recorded', [recorded]), value: '' };
  expect(prepareConditions(id, 'recorded', [cleared]).ok).toBe(false);
  expect(
    prepareConditions(id, 'recorded', [{ ...cleared, reason: 'Invalid reading' }])
  ).toMatchObject({
    body: { assignments: [{ kind: 'recorded', clear: true, reason: 'Invalid reading' }] },
  });
});
it('offers no page edit when every factor on the page is retired', async () => {
  vi.mocked(experimentDesignAPI.factors).mockResolvedValue({
    ...snapshot,
    data: { ...snapshot.data, factors: [{ ...factor, retired_at: experiment.created_at }] },
  });
  renderWithProviders(<DesignFactorsPanel experimentId={id} active readOnlyReason={null} />);
  await screen.findByRole('button', { name: 'Add factor' });
  expect(screen.queryByRole('button', { name: 'Edit page' })).toBeNull();
});
it('recovers a lost-response batch with the same body, key and original revision', async () => {
  vi.mocked(experimentDesignAPI.save).mockRejectedValueOnce(new NetworkError('Lost response'));
  const user = userEvent.setup();
  renderWithProviders(<DesignFactorsPanel experimentId={id} active readOnlyReason={null} />);
  await user.click(await screen.findByRole('button', { name: 'Edit factor Temperature' }));
  await user.clear(screen.getByLabelText('Name'));
  await user.type(screen.getByLabelText('Name'), 'Feed');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
  await user.click(screen.getByRole('button', { name: 'Recover saved factor batch' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved batch' }));
  await screen.findByText('Design changes saved.');
  const [first, retry] = vi.mocked(experimentDesignAPI.save).mock.calls;
  expect(retry.slice(0, 5)).toEqual(first.slice(0, 5));
  expect(experimentsAPI.get).toHaveBeenCalledTimes(1);
});
it('retains a conflicted draft and requires explicit revision review before another save', async () => {
  vi.mocked(experimentDesignAPI.save).mockRejectedValueOnce(
    new APIError(412, 'Precondition failed')
  );
  const user = userEvent.setup();
  renderWithProviders(<DesignFactorsPanel experimentId={id} active readOnlyReason={null} />);
  await user.click(await screen.findByRole('button', { name: 'Edit factor Temperature' }));
  await user.clear(screen.getByLabelText('Name'));
  await user.type(screen.getByLabelText('Name'), 'My draft');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText(/This experiment changed/);
  expect(screen.getByLabelText('Name')).toHaveValue('My draft');
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  vi.mocked(experimentsAPI.get).mockResolvedValue({ ...experiment, record_revision: '2' });
  vi.mocked(experimentDesignAPI.factors).mockResolvedValue({
    ...snapshot,
    etag: `"experiment:${id}:2"`,
  });
  await user.click(screen.getByRole('button', { name: 'Load latest design' }));
  await user.click(
    await screen.findByRole('button', { name: 'Use reviewed revision for my changes' })
  );
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(experimentDesignAPI.save).toHaveBeenCalledTimes(2));
  const [first, retry] = vi.mocked(experimentDesignAPI.save).mock.calls;
  expect(retry[4]).toBe(`"experiment:${id}:2"`);
  expect(retry[3]).not.toBe(first[3]);
  expect(retry[2]).toEqual(first[2]);
});

it('advances the suggested order for repeated paste and preserves an explicitly edited order', async () => {
  const onApply = vi.fn();
  const user = userEvent.setup();
  const view = renderWithProviders(
    <DesignUnitPaste firstPosition={1} disabled={false} onApply={onApply} />
  );
  await user.click(screen.getByText('Paste planned units'));
  await user.type(
    screen.getByRole('textbox', { name: 'Tab-separated planned units' }),
    'Feed A\ttreatment\nControl A\tcontrol'
  );
  await user.click(screen.getByRole('button', { name: 'Preview pasted units' }));
  await user.click(screen.getByRole('button', { name: 'Add 2 previewed units to draft' }));
  expect(onApply.mock.calls[0][0].map((row: { position: string }) => row.position)).toEqual([
    '1',
    '2',
  ]);
  view.rerender(<DesignUnitPaste firstPosition={3} disabled={false} onApply={onApply} />);
  expect(screen.getByLabelText('First order position')).toHaveValue(3);
  await user.type(
    screen.getByRole('textbox', { name: 'Tab-separated planned units' }),
    'Feed B\ttreatment'
  );
  await user.click(screen.getByRole('button', { name: 'Preview pasted units' }));
  await user.click(screen.getByRole('button', { name: 'Add 1 previewed units to draft' }));
  expect(onApply.mock.calls[1][0][0].position).toBe('3');
  await user.clear(screen.getByLabelText('First order position'));
  await user.type(screen.getByLabelText('First order position'), '42');
  view.rerender(<DesignUnitPaste firstPosition={4} disabled={false} onApply={onApply} />);
  expect(screen.getByLabelText('First order position')).toHaveValue(42);
});

it('validates pasted conditions using the selected planned unit identity', async () => {
  const unitId = plannedUnit.id;
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    etag: snapshot.etag,
    data: {
      total: 1,
      limit: 20,
      offset: 0,
      units: [plannedUnit],
    },
  });
  vi.mocked(experimentDesignAPI.conditions).mockResolvedValue({
    etag: snapshot.etag,
    data: { assignments: [], total: 0, limit: 2, offset: 0 },
  });
  const prepare = vi.spyOn(designDrafts, 'prepareConditions');
  const user = userEvent.setup();
  renderWithProviders(<DesignConditionsPanel experimentId={id} active readOnlyReason={null} />);
  await user.selectOptions(await screen.findByLabelText('Planned unit'), unitId);
  await user.click(await screen.findByRole('button', { name: 'Edit planned conditions' }));
  await user.click(screen.getByText('Paste planned conditions for this unit'));
  await user.type(screen.getByLabelText('Tab-separated planned conditions'), 'Temperature\t25');
  await user.click(screen.getByRole('button', { name: 'Preview pasted conditions' }));
  expect(prepare).toHaveBeenLastCalledWith(unitId, 'planned', [
    expect.objectContaining({ value: '25', factor }),
  ]);
  expect(screen.getByRole('button', { name: 'Apply preview to draft' })).toBeEnabled();
  prepare.mockRestore();
});
