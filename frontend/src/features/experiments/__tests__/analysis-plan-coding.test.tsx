import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { testQueryWrapper } from '@/__tests__/query-client';
import { makeQueryClient } from '@/lib/query-client';
import { DesignAnalysisPlanPanel } from '../components/design-analysis-plan-panel';
import {
  experiment,
  initial,
  plan,
  respond,
  revisionReceipt,
  setupRequests,
} from './analysis-plan-fixtures';
import { factor } from './experiment-design-fixtures';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

afterEach(() => vi.unstubAllGlobals());

it('shows the suggested quadratic and numeric coding and lets the scientist replace both', async () => {
  const factorId = 'dddddddd-1111-4222-8333-444444444444';
  const document = {
    schema_version: 1,
    effects_model: 'main_effects' as const,
    factor_codings: [{ factor_id: factorId, coding: 'categories' as const }],
  };
  const current = {
    ...initial,
    revision: 2,
    document,
    changed_fields: [
      { path: '/document/factor_codings', before: null, after: document.factor_codings },
    ],
  };
  let revision = 1;
  const { writes } = setupRequests({
    read: () =>
      respond({
        ...plan,
        current: revision === 2 ? current : initial,
        revisions: revision === 2 ? [current] : [initial],
        effects_model_suggestion: { model: 'full_quadratic', reason: 'supports_full_quadratic' },
        model_factors: [{ id: factorId, name: 'Dose' }],
        effects_factor_coding_suggestions: [
          { factor_id: factorId, name: 'Dose', coding: 'number' },
        ],
      }),
    write: () => {
      revision += 1;
      return revisionReceipt();
    },
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  expect(await screen.findByText('Full quadratic (suggested)')).toBeVisible();
  expect(screen.getByText('Number (suggested)')).toBeVisible();
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const select = dialog.getByRole('combobox', { name: 'Dose' });
  const model = dialog.getByRole('combobox', { name: 'Effects model' });
  expect(model).toHaveDisplayValue('Full quadratic (suggested)');
  expect(select).toHaveDisplayValue('Number (suggested)');
  await user.selectOptions(model, 'main_effects');
  await user.selectOptions(select, 'categories');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document,
    change_reason: 'protocol_update',
  });
  expect(await screen.findByText('Factor coding: Not set → Dose (Categories)')).toBeVisible();

  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const reopened = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const coding = reopened.getByRole('combobox', { name: 'Dose' });
  const savedModel = reopened.getByRole('combobox', { name: 'Effects model' });
  expect(savedModel).toHaveDisplayValue('Main effects');
  expect(coding).toHaveDisplayValue('Categories');
  await user.selectOptions(savedModel, '');
  await user.selectOptions(coding, '');
  expect(coding).toHaveDisplayValue('Number (suggested)');
  await user.click(reopened.getByRole('radio', { name: 'Cleanup' }));
  await user.click(reopened.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[1]?.body))).toEqual({
    document: { schema_version: 1 },
    change_reason: 'cleanup',
  });
});

it('adds a ratio target to the selected response and removes it in the next revision', async () => {
  const factorId = 'dddddddd-1111-4222-8333-444444444444';
  const target = {
    response_id: 'ratio',
    factor_id: factorId,
    level: 'High',
    reference_level: 'Low',
    ratio_low: 0.8,
    ratio_high: 1.25,
  };
  const current = {
    ...initial,
    revision: 2,
    document: { schema_version: 1, equivalence_targets: [target] },
  };
  let revision = 1;
  const { writes } = setupRequests({
    read: () =>
      respond({
        ...plan,
        current: revision === 2 ? current : initial,
        equivalence_factors: [{ id: factorId, name: 'Dose', levels: ['Low', 'High'] }],
        response_options: [
          { id: 'raw', label: 'Activity', scale: 'raw', retired: false, unit_symbol: null },
          { id: 'ratio', label: 'Titer', scale: 'log', retired: false, unit_symbol: 'g/L' },
        ],
      }),
    write: () => {
      revision += 1;
      return revisionReceipt();
    },
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const editor = within(dialog.getByRole('region', { name: 'Equivalence targets' }));
  await user.selectOptions(editor.getByLabelText('Response'), 'ratio');
  await user.selectOptions(editor.getByLabelText('Level', { exact: true }), 'High');
  await user.selectOptions(editor.getByLabelText('Reference level'), 'Low');
  await user.type(editor.getByLabelText('Lower ratio'), '0.8');
  await user.type(editor.getByLabelText('Upper ratio'), '1.25');
  await user.click(editor.getByRole('button', { name: 'Add target' }));
  expect(editor.getByText('Titer · Dose High vs Low · 0.8 to 1.25×')).toBeVisible();
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: {
      schema_version: 1,
      equivalence_targets: [
        {
          response_id: 'ratio',
          factor_id: factorId,
          level: 'High',
          reference_level: 'Low',
          ratio_low: 0.8,
          ratio_high: 1.25,
        },
      ],
    },
    change_reason: 'protocol_update',
  });

  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const reopened = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  await user.click(reopened.getByRole('button', { name: /Remove target Titer/ }));
  await user.click(reopened.getByRole('radio', { name: 'Cleanup' }));
  await user.click(reopened.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[1]?.body))).toEqual({
    document: { schema_version: 1 },
    change_reason: 'cleanup',
  });
});

it('sets a one-sided response limit and removes it in the next revision', async () => {
  const current = {
    ...initial,
    revision: 2,
    document: { schema_version: 1, response_limits: [{ response_id: 'titer', upper: 5.25 }] },
    changed_fields: [
      {
        path: '/document/response_limits',
        before: null,
        after: [{ response_id: 'titer', upper: 5.25 }],
      },
    ],
  };
  let revision = 1;
  const { writes } = setupRequests({
    read: () =>
      respond({
        ...plan,
        current: revision === 2 ? current : initial,
        revisions: revision === 2 ? [current] : [initial],
        response_options: [
          { id: 'raw', label: 'Activity', scale: 'raw', retired: false, unit_symbol: null },
          { id: 'titer', label: 'Titer', scale: 'log', retired: false, unit_symbol: 'g/L' },
        ],
      }),
    write: () => {
      revision += 1;
      return revisionReceipt();
    },
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const editor = within(dialog.getByRole('region', { name: 'Response limits' }));
  await user.selectOptions(editor.getByLabelText('Response'), 'titer');
  const upper = editor.getByLabelText('Upper (g/L)');
  const setLimits = editor.getByRole('button', { name: 'Set limits' });
  expect(setLimits).toBeDisabled();
  await user.type(upper, '0');
  expect(editor.getByRole('alert')).toHaveTextContent('Bounds must be positive');
  expect(setLimits).toBeDisabled();
  await user.clear(upper);
  await user.type(upper, '5.25');
  await user.click(setLimits);
  expect(editor.getByText('Titer · Upper 5.25 g/L')).toBeVisible();
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  expect(
    await screen.findByText('Response limits: Not set → Titer (Upper 5.25 g/L)')
  ).toBeVisible();
  expect(screen.getByText('Titer · Upper 5.25 g/L')).toBeVisible();
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1, response_limits: [{ response_id: 'titer', upper: 5.25 }] },
    change_reason: 'protocol_update',
  });

  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  await user.click(screen.getByRole('button', { name: 'Remove limits for Titer' }));
  await user.click(screen.getByRole('radio', { name: 'Cleanup' }));
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[1]?.body))).toEqual({
    document: { schema_version: 1 },
    change_reason: 'cleanup',
  });
});

it('labels retired responses in both editors and lets their declarations be removed', async () => {
  const factorId = 'dddddddd-1111-4222-8333-444444444444';
  const target = {
    response_id: 'retired-id',
    factor_id: factorId,
    level: 'High',
    reference_level: 'Low',
    low: -1,
    high: 1,
  };
  const { writes } = setupRequests({
    read: () =>
      respond({
        ...plan,
        current: {
          ...initial,
          document: {
            schema_version: 1,
            equivalence_targets: [target],
            response_limits: [{ response_id: 'retired-id', upper: 5 }],
          },
        },
        equivalence_factors: [{ id: factorId, name: 'Dose', levels: ['Low', 'High'] }],
        response_options: [
          { id: 'retired-id', label: 'Titer', scale: 'raw', retired: true, unit_symbol: 'g/L' },
          { id: 'active-id', label: 'Activity', scale: 'raw', retired: false, unit_symbol: null },
        ],
      }),
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  expect(dialog.getByText('Titer (retired) · Upper 5 g/L')).toBeVisible();
  expect(dialog.getByText('Titer (retired) · Dose High vs Low · -1 to 1')).toBeVisible();
  for (const menu of dialog.getAllByRole('combobox', { name: 'Response' })) {
    expect(within(menu).getAllByRole('option')).toHaveLength(1);
    expect(menu).toHaveDisplayValue('Activity');
  }
  await user.click(dialog.getByRole('button', { name: 'Remove limits for Titer (retired)' }));
  await user.click(dialog.getByRole('button', { name: /Remove target Titer \(retired\)/ }));
  await user.click(dialog.getByRole('radio', { name: 'Cleanup' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1 },
    change_reason: 'cleanup',
  });
});

it('authors factor strata and reads the labels stored on planned units', async () => {
  const { writes } = setupRequests({
    units: [
      {
        id: 'eeeeeeee-1111-4222-8333-444444444444',
        position: 1,
        current_run_id: null,
        label: 'Reactor 1',
        sample_role: 'treatment',
        design_role: 'factorial',
        replicate_kind: 'independent',
        block_label: null,
        whole_plot_label: 'Media batch 3',
        replicate_group: null,
        placement: null,
        note: null,
        retired_at: null,
      },
    ],
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const stratum = await dialog.findByRole('combobox', { name: 'Temperature stratum' });
  expect(stratum).toHaveDisplayValue('Undeclared');
  await user.selectOptions(stratum, 'sub_plot');
  expect(stratum).toHaveDisplayValue('Sub-plot');
  await user.selectOptions(stratum, 'whole_plot');
  await user.click(dialog.getByText('Whole-plot labels'));
  expect(await dialog.findByText('Media batch 3')).toBeVisible();
  expect(dialog.getByText('Reactor 1')).toBeVisible();
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: {
      schema_version: 1,
      factor_strata: [{ factor_id: factor.id, stratum: 'whole_plot' }],
    },
    change_reason: 'protocol_update',
  });
});

it('saves one pair with a subset and keeps the selection through an unrelated edit', async () => {
  const feed = 'dddddddd-1111-4222-8333-444444444444';
  const dose = 'aaaaaaaa-1111-4222-8333-444444444444';
  const document = {
    schema_version: 1,
    effects_model: 'two_factor_interactions' as const,
    model_factor_ids: [dose, factor.id],
    interaction_factor_ids: [dose, factor.id],
  };
  const current = {
    ...initial,
    revision: 2,
    document,
    changed_fields: [
      { path: '/document/model_factor_ids', before: null, after: document.model_factor_ids },
      {
        path: '/document/interaction_factor_ids',
        before: null,
        after: document.interaction_factor_ids,
      },
    ],
  };
  let saved = false;
  const { writes } = setupRequests({
    read: () =>
      respond({
        ...plan,
        model_factors: [factor, { id: feed, name: 'Feed' }, { id: dose, name: 'Dose' }],
        ...(saved && { current, revisions: [current] }),
      }),
    write: () => {
      saved = true;
      return revisionReceipt();
    },
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.selectOptions(dialog.getByLabelText('Effects model'), 'two_factor_interactions');
  const pair = dialog.getByLabelText('Interaction');
  await user.selectOptions(pair, 'Temperature × Feed');
  await user.click(dialog.getByRole('checkbox', { name: 'Feed' }));
  expect(pair).toHaveDisplayValue('All pairs');
  expect(within(pair).queryByText('Temperature × Feed')).toBeNull();
  await user.selectOptions(pair, 'Temperature × Dose');
  const save = dialog.getByRole('button', { name: 'Save changes' });
  expect(save).toBeDisabled();
  await user.type(dialog.getByLabelText('Reason (required)'), 'Check dose by temperature');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(save);
  expect(await screen.findByText('Model factors: All factors → Dose, Temperature')).toBeVisible();
  expect(
    screen.getByText('Selected interaction: No selected pair → Dose × Temperature')
  ).toBeVisible();
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { ...document, model_factor_ids: [factor.id, dose] },
    reason: 'Check dose by temperature',
    change_reason: 'protocol_update',
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const reopened = within(screen.getByRole('dialog'));
  expect(reopened.getByLabelText('Interaction')).toHaveDisplayValue('Temperature × Dose');
  expect(reopened.getByRole('checkbox', { name: 'Feed' })).not.toBeChecked();
  await user.selectOptions(reopened.getByLabelText('Primary question'), 'best_condition');
  await user.click(reopened.getByRole('radio', { name: 'Correction' }));
  await user.click(reopened.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(JSON.parse(String(writes()[1]?.body))).toEqual({
    document: { ...document, primary_question: 'best_condition' },
    change_reason: 'correction',
  });
});
