import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { Condition, Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentDetail, ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { ConditionDraftEditor } from '../components/condition-draft-editor';
import { DesignConditionsPanel } from '../components/design-conditions-panel';
import { DesignFactorsPanel } from '../components/design-factors-panel';
import { DesignUnitPaste } from '../components/design-unit-paste';
import { DesignUnitsPanel } from '../components/design-units-panel';
import { ExperimentDesign } from '../components/experiment-design';
import { UnitDraftEditor } from '../components/unit-draft-editor';
import {
  conditionDraft,
  factorDraft,
  prepareConditions,
  prepareFactors,
  prepareUnits,
  unitDraft,
} from '../lib/design-drafts';
import {
  command,
  connectionLost,
  plannedUnit,
  renderStudy,
  serveCapabilities,
  studyEtag,
  versioned,
} from './api-fixtures';
import { factor, id, snapshot } from './experiment-design-fixtures';

const STUDY = '/api/experiments/{experiment_id}';
const FACTORS = '/api/experiments/{experiment_id}/factors';
const UNITS = '/api/experiments/{experiment_id}/design-units';
const CONDITIONS = '/api/experiments/{experiment_id}/conditions';
const CONTROL = '/api/experiments/{experiment_id}/analysis-plan/control-preview';
const SAVE = { name: 'Save changes' };
const factorPanel = <DesignFactorsPanel experimentId={id} active readOnlyReason={null} />;
const conditionPanel = <DesignConditionsPanel experimentId={id} active readOnlyReason={null} />;
const selectedUnit = plannedUnit({
  id: 'aaaaaaaa-1111-4222-8333-444444444444',
  label: 'Selected unit',
  sample_role: 'treatment',
});
const experiment = experimentFixture({ id });
const receipt: ExperimentReceipt = {
  receipt_id: id,
  idempotency_key: 'ui-test',
  status_code: 200,
  operation: 'experiment.factors.edit',
  committed_at: experiment.created_at,
  result: { kind: 'experiment', id, record_revision: '1', context_revision: '1' },
};
let api: ApiFetchStub;
const serveFactors = (...factors: Factor[]) =>
  api.on('get', FACTORS, () => versioned({ ...snapshot.data, factors, total: factors.length }));
const serveUnits = (...units: PlannedUnit[]) =>
  api.on('get', UNITS, () => versioned({ units, total: units.length, limit: 20, offset: 0 }));
beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', STUDY, experiment);
  api.on('get', '/api/units', []);
  serveFactors(factor);
  serveUnits();
  api.on('get', CONDITIONS, () => versioned({ assignments: [], total: 0, limit: 2, offset: 0 }));
  api.on('post', CONTROL, {
    before: { status: 'none', factors: [] },
    after: { status: 'none', factors: [] },
    changed: false,
  });
  api.on('put', FACTORS, receipt);
  api.on('put', UNITS, receipt);
  api.on('put', CONDITIONS, receipt);
});
it.each(['inputs_changed', 'scientific_catalogue_changed'])(
  'reviews the control change before writing the role and reuses the reviewed batch after %s',
  async (code) => {
    const user = userEvent.setup();
    serveUnits(selectedUnit);
    const control = { factor_id: factor.id, factor_name: factor.name };
    api.on('post', CONTROL, {
      before: { status: 'identified', factors: [{ ...control, value: '28' }] },
      after: { status: 'ambiguous', factors: [{ ...control, value: null }] },
      changed: true,
    });
    api.on('put', UNITS, inTurn(refusal(409, { code }), receipt));
    await renderStudy(<DesignUnitsPanel experimentId={id} active readOnlyReason={null} />);
    await user.click(await screen.findByRole('button', { name: 'Edit Selected unit' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'Sample role' }), 'control');
    const save = () => user.click(screen.getByRole('button', SAVE));
    await save();
    const dialog = within(await screen.findByRole('alertdialog'));
    expect(dialog.getByText('Temperature = 28')).toBeVisible();
    expect(dialog.getByText(/Ambiguous/)).toBeVisible();
    await user.click(dialog.getByRole('button', { name: 'Back to editing' }));
    expect(api.requestsTo('put', UNITS)).toHaveLength(0);
    await save();
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', SAVE));
    expect(await screen.findByText('The data changed. Retry the save.')).toBeVisible();
    await user.click(await screen.findByRole('button', { name: 'Retry saved batch' }));
    await screen.findByText('Design changes saved.');
    expect(api.requestsTo('post', CONTROL)).toHaveLength(2);
    const [first, retry] = api.requestsTo('put', UNITS).map(command);
    expect(first.body).toEqual({ units: [{ id: selectedUnit.id, sample_role: 'control' }] });
    expect(first.body).toEqual(api.lastRequest('post', CONTROL).body);
    expect(retry).toEqual(first);
  }
);

const unknownKinds = ['__proto__', 'ordinal'] as const;

describe.each(unknownKinds)('factor kind %s', (unknown) => {
  const kind = unknown as Factor['kind'];

  it.each(['outer', 'version'] as const)(
    'excludes an unknown %s kind from row and page edits',
    async (field) => {
      const unsupported =
        field === 'outer'
          ? { ...factor, kind }
          : { ...factor, active_version: { ...factor.active_version, kind } };
      const pressure = {
        ...factor,
        id: selectedUnit.id,
        name: 'Pressure',
        active_version: { ...factor.active_version, name: 'Pressure' },
      };
      serveFactors(unsupported, pressure);
      await renderStudy(factorPanel);
      const user = userEvent.setup();

      const row = await screen.findByRole('row', { name: /Temperature/ });
      expect(within(row).getByText('Unknown factor type')).toBeVisible();
      expect(within(row).getByRole('button', { name: 'Edit factor Temperature' })).toBeDisabled();
      const pageEdit = screen.getByRole('button', { name: 'Edit page' });
      await waitFor(() => expect(pageEdit).toBeEnabled());
      await user.click(pageEdit);
      expect(screen.getAllByRole('textbox', { name: 'Name' })).toHaveLength(1);
      expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Pressure');
      await user.click(screen.getByRole('button', SAVE));
      expect(api.requestsTo('put', FACTORS)).toHaveLength(0);
      expect(prepareFactors([factorDraft(unsupported)])).toEqual({
        ok: false,
        errors: ['Temperature: Unknown factor type'],
      });
    }
  );

  it.each(['outer', 'version'] as const)(
    'blocks condition edits for an unknown %s kind',
    async (field) => {
      const unsupported =
        field === 'outer'
          ? { ...factor, kind }
          : { ...factor, active_version: { ...factor.active_version, kind } };
      serveFactors(unsupported);
      serveUnits(selectedUnit);
      await renderStudy(conditionPanel);
      const user = userEvent.setup();
      const select = await screen.findByLabelText('Planned unit');
      await within(select).findByRole('option', { name: 'Selected unit' });
      await user.selectOptions(select, selectedUnit.id);

      expect(await screen.findByText('Unknown factor type')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Edit planned conditions' })).toBeDisabled();
      expect(screen.getByRole('button', { name: 'Edit recorded conditions' })).toBeDisabled();
      const draft = { ...conditionDraft(unsupported, 'planned', []), value: '2' };
      expect(prepareConditions(id, 'planned', [draft])).toEqual({
        ok: false,
        errors: ['Temperature — planned: Unknown factor type'],
      });
      const editor = await renderStudy(
        <ConditionDraftEditor draft={draft} kind="planned" units={[]} update={vi.fn()} />
      );
      expect(within(editor.container).getByText('Unknown factor type')).toBeVisible();
      expect(within(editor.container).queryByLabelText(/Planned value/)).not.toBeInTheDocument();
    }
  );
});

it.each(['', '__proto__', 'paired_batch'])(
  'keeps unfamiliar stored unit values visible as Unknown (%s)',
  async (value) => {
    const draft = unitDraft({
      ...selectedUnit,
      sample_role: value,
      design_role: value,
      replicate_kind: value,
    });
    await renderStudy(
      <UnitDraftEditor draft={draft} index={0} update={vi.fn()} onRemove={vi.fn()} />
    );

    expect(screen.getByLabelText('Sample role')).toHaveDisplayValue('Unknown');
    expect(screen.getByLabelText('Design role')).toHaveDisplayValue('Unknown');
    expect(screen.getByLabelText('Replicate kind')).toHaveDisplayValue('Unknown');
    expect(screen.getByLabelText('Replicate kind')).toHaveValue(value);
    expect(screen.getByLabelText('Replicate kind')).toBeEnabled();
    // An unrelated edit must still submit: the unchanged stored value is not sent.
    expect(screen.getByLabelText('Sample role')).toBeValid();
    expect(screen.getByLabelText('Design role')).toBeValid();
    expect(screen.getByLabelText('Replicate kind')).toBeValid();
  }
);

it.each(['__proto__', 'paused'])(
  'disables a design save when the current study state becomes %s',
  async (status) => {
    const onAssignRuns = vi.fn();
    const view = await renderStudy(
      <ExperimentDesign experiment={experiment} active onAssignRuns={onAssignRuns} />
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Edit factor Temperature' }));
    await user.type(screen.getByRole('textbox', { name: 'Name' }), ' revised');
    view.rerender(
      <ExperimentDesign
        experiment={{ ...experiment, status: status as ExperimentDetail['status'] }}
        active
        onAssignRuns={onAssignRuns}
      />
    );

    const panel = within(screen.getByRole('tabpanel', { name: 'Factors' }));
    expect(
      panel.getByText('Unknown experiment status. This experiment is read-only.')
    ).toBeVisible();
    const save = panel.getByRole('button', SAVE);
    expect(save).toBeDisabled();
    await user.click(save);
    expect(api.requestsTo('put', FACTORS)).toHaveLength(0);
  }
);

it.each(['__proto__', 'paused'])(
  'rejects a reviewed design revision in study state %s',
  async (status) => {
    api.on('put', FACTORS, inTurn(refusal(412, 'Precondition failed'), receipt));
    api.on('get', STUDY, {
      ...experiment,
      status: status as ExperimentDetail['status'],
      record_revision: '2',
    });
    await renderStudy(factorPanel);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Edit factor Temperature' }));
    await user.type(screen.getByRole('textbox', { name: 'Name' }), ' revised');
    await user.click(screen.getByRole('button', SAVE));
    await screen.findByText(/This experiment changed/);
    api.on('get', FACTORS, () => versioned(snapshot.data, '2'));
    await user.click(screen.getByRole('button', { name: 'Load latest design' }));

    expect(
      await screen.findByText('These changes cannot be applied to the latest experiment.')
    ).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Use reviewed revision for my changes' })
    ).toBeDisabled();
    expect(screen.getByRole('button', SAVE)).toBeDisabled();
    expect(api.requestsTo('put', FACTORS)).toHaveLength(1);
  }
);

it('requires explicit canonical choice and sample roles without inventing defaults', () => {
  const numeric = { ...factorDraft(), name: 'Feed', kind: 'numeric' };
  expect(prepareFactors([numeric]).ok).toBe(false);
  expect(prepareFactors([{ ...numeric, unitChoice: 'dimensionless' }]).ok).toBe(true);
  expect(prepareUnits([unitDraft()]).ok).toBe(false);
  expect(prepareUnits([{ ...unitDraft(), sample_role: 'control' }]).ok).toBe(true);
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
it('recovers a lost-response batch with the same body, key and original revision', async () => {
  api.on('put', FACTORS, inTurn(connectionLost, receipt));
  const user = userEvent.setup();
  await renderStudy(factorPanel);
  await user.click(await screen.findByRole('button', { name: 'Edit factor Temperature' }));
  await user.clear(screen.getByLabelText('Name'));
  await user.type(screen.getByLabelText('Name'), 'Feed');
  await user.click(screen.getByRole('button', SAVE));
  await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
  await user.click(screen.getByRole('button', { name: 'Recover saved factor batch' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved batch' }));
  await screen.findByText('Design changes saved.');
  const [first, retry] = api.requestsTo('put', FACTORS).map(command);
  expect(retry).toEqual(first);
  expect(api.requestsTo('get', STUDY)).toHaveLength(1);
});
it('retains a conflicted draft and requires explicit revision review before another save', async () => {
  api.on('put', FACTORS, inTurn(refusal(412, 'Precondition failed'), receipt));
  const user = userEvent.setup();
  await renderStudy(factorPanel);
  await user.click(await screen.findByRole('button', { name: 'Edit factor Temperature' }));
  await user.clear(screen.getByLabelText('Name'));
  await user.type(screen.getByLabelText('Name'), 'My draft');
  await user.click(screen.getByRole('button', SAVE));
  await screen.findByText(/This experiment changed/);
  expect(screen.getByLabelText('Name')).toHaveValue('My draft');
  expect(screen.getByRole('button', SAVE)).toBeDisabled();
  api.on('get', STUDY, { ...experiment, record_revision: '2' });
  api.on('get', FACTORS, () => versioned(snapshot.data, '2'));
  await user.click(screen.getByRole('button', { name: 'Load latest design' }));
  await user.click(
    await screen.findByRole('button', { name: 'Use reviewed revision for my changes' })
  );
  await user.click(screen.getByRole('button', SAVE));
  await waitFor(() => expect(api.requestsTo('put', FACTORS)).toHaveLength(2));
  const [first, retry] = api.requestsTo('put', FACTORS).map(command);
  expect(retry.revision).toBe(studyEtag('2'));
  expect(retry.key).not.toBe(first.key);
  expect(retry.body).toEqual(first.body);
});

it('advances the suggested order for repeated paste and preserves an explicitly edited order', async () => {
  const onApply = vi.fn();
  const user = userEvent.setup();
  const view = await renderStudy(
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

it('requires a run only for recorded condition edits', async () => {
  const bound = { ...selectedUnit, id: factor.id, current_run_id: id, label: 'Executed unit' };
  serveUnits(selectedUnit, bound);
  const user = userEvent.setup();
  await renderStudy(conditionPanel);
  const select = await screen.findByLabelText('Planned unit');
  await user.selectOptions(select, selectedUnit.id);
  const recordedEdit = await screen.findByRole('button', { name: 'Edit recorded conditions' });
  expect(recordedEdit).toBeDisabled();
  expect(recordedEdit).toHaveAccessibleDescription('Assign a run to edit recorded conditions.');
  expect(screen.getByRole('button', { name: 'Edit planned conditions' })).toBeEnabled();
  expect(screen.getByText('Assign a run to edit recorded conditions.')).toBeVisible();
  await user.selectOptions(select, bound.id);
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Edit recorded conditions' })).toBeEnabled()
  );
});

it('validates pasted conditions using the selected planned unit identity', async () => {
  const unitId = selectedUnit.id;
  serveUnits(selectedUnit);
  const user = userEvent.setup();
  await renderStudy(conditionPanel);
  await user.selectOptions(await screen.findByLabelText('Planned unit'), unitId);
  await user.click(await screen.findByRole('button', { name: 'Edit planned conditions' }));
  await user.click(screen.getByText('Paste planned conditions for this unit'));
  await user.type(screen.getByLabelText('Tab-separated planned conditions'), 'Temperature\t25');
  await user.click(screen.getByRole('button', { name: 'Preview pasted conditions' }));
  await user.click(screen.getByRole('button', { name: 'Apply preview to draft' }));
  await user.click(screen.getByRole('button', SAVE));
  await screen.findByText('Design changes saved.');
  expect(api.lastRequest('put', CONDITIONS).body).toEqual({
    assignments: [{ unit_id: unitId, factor_id: factor.id, kind: 'planned', value_numeric: '25' }],
  });
});

it('keeps a planned value editable when the control preview fails before submission', async () => {
  serveUnits({ ...selectedUnit, sample_role: 'control' });
  api.on('post', CONTROL, connectionLost);
  const user = userEvent.setup();
  await renderStudy(conditionPanel);
  await user.selectOptions(await screen.findByLabelText('Planned unit'), selectedUnit.id);
  await user.click(await screen.findByRole('button', { name: 'Edit planned conditions' }));
  const value = screen.getByLabelText(/Planned value ·/);
  await user.type(value, '28');
  await user.click(screen.getByRole('button', SAVE));
  expect(await screen.findByText(/Could not check the control/)).toBeVisible();
  expect(value).toBeEnabled();
  expect(value).toHaveValue('28');
  expect(api.requestsTo('put', CONDITIONS)).toHaveLength(0);
  expect(screen.queryByRole('button', { name: 'Retry saved batch' })).toBeNull();
});

describe('condition conflict review', () => {
  const runA = 'bbbbbbbb-1111-4222-8333-444444444444';
  const runB = 'cccccccc-1111-4222-8333-444444444444';
  const gramsPerLitre = 'dddddddd-1111-4222-8333-444444444444';
  const millimolar = 'eeeeeeee-1111-4222-8333-444444444444';
  const glucose: Factor = {
    ...factor,
    name: 'Glucose',
    active_version: {
      ...factor.active_version,
      name: 'Glucose',
      unit_id: gramsPerLitre,
      dimensionless: false,
    },
  };
  const redefined = (version: Partial<Factor['active_version']>): Factor => ({
    ...glucose,
    active_version: {
      ...glucose.active_version,
      id: runB,
      version: 2,
      ...version,
    },
  });
  const bound = { ...selectedUnit, current_run_id: runA };
  const accept = { name: 'Use reviewed revision for my changes' };

  function serveDesign(revision: string, current: Factor[], unit: PlannedUnit) {
    api.on('get', STUDY, { ...experiment, record_revision: revision });
    const listed = <T extends { retired_at: string | null }>(items: T[], query: URLSearchParams) =>
      items.filter((item) => query.get('include_retired') === 'true' || !item.retired_at);
    api.on('get', FACTORS, ({ query }) => {
      const factors = listed(current, query);
      const offset = Number(query.get('offset')),
        limit = Number(query.get('limit'));
      return versioned(
        { factors: factors.slice(offset, offset + limit), total: factors.length, limit, offset },
        revision
      );
    });
    api.on('get', UNITS, ({ query }) => {
      const units = listed([unit], query);
      return versioned({ units, total: units.length, limit: 20, offset: 0 }, revision);
    });
    api.on('get', CONDITIONS, () =>
      versioned({ assignments: [], total: 0, limit: 2, offset: 0 }, revision)
    );
  }

  async function reviewConflict(
    current: Factor[],
    unit: PlannedUnit,
    { includeRetired = false, original = bound as PlannedUnit } = {}
  ) {
    const kind = original.current_run_id ? 'recorded' : 'planned';
    const concentration = { unit_type: 'concentration', base_unit_id: null };
    api.on('get', '/api/units', [
      unitFixture({ ...concentration, id: gramsPerLitre, name: 'gram per litre', symbol: 'g/L' }),
      unitFixture({ ...concentration, id: millimolar, name: 'millimolar', symbol: 'mM' }),
    ]);
    serveDesign('1', [glucose], original);
    api.on('put', CONDITIONS, inTurn(refusal(412, 'Precondition failed'), receipt));
    const user = userEvent.setup();
    await renderStudy(conditionPanel);
    if (includeRetired)
      await user.click(screen.getByRole('checkbox', { name: 'Include retired units and factors' }));
    await user.selectOptions(await screen.findByLabelText('Planned unit'), original.id);
    await user.click(await screen.findByRole('button', { name: `Edit ${kind} conditions` }));
    await user.type(screen.getByLabelText(/value · g\/L/), '8.2');
    if (kind === 'recorded') await user.type(screen.getByLabelText(/Provenance/), 'Run A lab note');
    await user.click(screen.getByRole('button', SAVE));
    await screen.findByText(/This experiment changed/);
    serveDesign('2', current, unit);
    await user.click(screen.getByRole('button', { name: 'Load latest design' }));
    await screen.findByRole('heading', { name: 'Latest saved design' });
    return user;
  }

  it.each([
    {
      change: 'changed unit',
      current: [redefined({ unit_id: millimolar })],
      unit: bound,
      reason: 'The unit of Glucose changed from g/L to mM.',
    },
    {
      change: 'changed definition under the same unit',
      current: [redefined({ name: 'Glucose feed' })],
      unit: bound,
      reason: 'The definition of Glucose changed.',
    },
    {
      change: 'retired factor',
      current: [{ ...glucose, retired_at: experiment.created_at }],
      unit: bound,
      reason: 'Glucose was retired.',
    },
    {
      change: 'retired factor that stays listed',
      current: [{ ...glucose, retired_at: experiment.created_at }],
      unit: bound,
      options: { includeRetired: true },
      reason: 'Glucose was retired.',
    },
    {
      change: 'retired unassigned unit',
      current: [glucose],
      unit: { ...selectedUnit, retired_at: experiment.created_at },
      options: { original: selectedUnit },
      reason: 'Selected unit was retired.',
    },
    {
      change: 'changed run',
      current: [glucose],
      unit: { ...bound, current_run_id: runB },
      reason: 'The run assigned to Selected unit changed.',
    },
  ])('refuses to reapply a draft after a $change', async ({ current, unit, options, reason }) => {
    const user = await reviewConflict(current, unit, options);

    expect(screen.getByText(reason)).toBeVisible();
    expect(screen.getByRole('button', accept)).toBeDisabled();
    expect(screen.getByRole('button', SAVE)).toBeDisabled();
    await user.click(screen.getByRole('button', accept));
    await user.click(screen.getByRole('button', SAVE));
    expect(api.requestsTo('put', CONDITIONS)).toHaveLength(1);
  });

  it('starts again from the current unit after a refused draft is cancelled', async () => {
    const user = await reviewConflict([redefined({ unit_id: millimolar })], bound);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    const edit = await screen.findByRole('button', {
      name: 'Edit recorded conditions',
    });
    await waitFor(() => expect(edit).toBeEnabled());
    await user.click(edit);
    expect(screen.getByLabelText('Recorded value · mM')).toHaveValue('');
  });

  it('reapplies a draft when the revision changed elsewhere', async () => {
    const user = await reviewConflict([{ ...glucose, position: 2 }], {
      ...bound,
      note: 'Moved to the second bench',
    });
    await user.click(screen.getByRole('button', accept));
    await user.click(screen.getByRole('button', SAVE));
    await screen.findByText('Design changes saved.');

    const [first, retry] = api.requestsTo('put', CONDITIONS).map(command);
    expect(retry.revision).toBe(studyEtag('2'));
    expect(retry.body).toEqual(first.body);
  });

  it('reapplies a draft whose factor moved past a page of retired factors', async () => {
    const retired = Array.from({ length: 20 }, (_, index) => ({
      ...factor,
      id: `99999999-1111-4222-8333-${String(index).padStart(12, '0')}`,
      name: `Retired ${index + 1}`,
      retired_at: experiment.created_at,
    }));
    const user = await reviewConflict([...retired, { ...glucose, position: 21 }], bound, {
      includeRetired: true,
    });
    await user.click(screen.getByRole('button', accept));
    await user.click(screen.getByRole('button', SAVE));
    await screen.findByText('Design changes saved.');
    expect(api.lastRequest('put', CONDITIONS).headers.get('If-Match')).toBe(studyEtag('2'));
  });

  it('refuses a review whose unit and factors come from different revisions', async () => {
    const user = await reviewConflict([glucose], bound);
    api.on('get', UNITS, () => versioned({ units: [bound], total: 1, limit: 20, offset: 0 }, '3'));
    await user.click(screen.getByRole('button', { name: 'Load latest design' }));
    expect(
      await screen.findByText('Could not load the latest design. Your draft is preserved.')
    ).toBeVisible();
  });
});
