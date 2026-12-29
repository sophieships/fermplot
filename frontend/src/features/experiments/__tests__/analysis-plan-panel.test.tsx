import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { AnalysisPlanRevision } from '@/lib/api/endpoints/experiment-analysis-plan';
import { makeQueryClient } from '@/lib/query-client';
import type { SessionOperation } from '@/lib/validation/capabilities.schema';
import { ExperimentDesign } from '../components/experiment-design';
import {
  experiment,
  initial,
  plan,
  respond,
  revisionReceipt,
  setupRequests,
} from './analysis-plan-fixtures';

const session = vi.hoisted(() => ({ role: 'scientist', canPlan: true }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: session.role } },
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => {
  const permits = (operation: SessionOperation) =>
    operation !== 'experiments.design.write' || session.canPlan;
  return {
    useSessionCapabilities: () => ({
      can: permits,
      retains: permits,
      writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
    }),
  };
});

beforeEach(() => {
  session.role = 'scientist';
  session.canPlan = true;
});
afterEach(() => vi.unstubAllGlobals());

function design(row = experiment, active = true) {
  return <ExperimentDesign experiment={row} active={active} onAssignRuns={vi.fn()} />;
}

function renderDesign(row = experiment) {
  return renderAt('/', design(row), { wrapper: testQueryWrapper(makeQueryClient()) });
}

async function openRevision() {
  const user = userEvent.setup();
  await renderDesign();
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  return {
    user,
    dialog: within(screen.getByRole('dialog', { name: 'Revise analysis plan' })),
  };
}

it('shows an unpinned plan at the end of Design without a revise action', async () => {
  setupRequests({
    read: () =>
      respond({ ...plan, current: null, revisions: [], total: 0, missing_declarations: [] }),
  });
  await renderDesign();

  const design = screen.getByRole('region', { name: 'Experiment design' });
  const section = within(design).getByRole('region', { name: 'Analysis plan' });
  expect(await within(section).findByText('Not started')).toBeVisible();
  expect(within(section).queryByRole('button', { name: 'Revise' })).not.toBeInTheDocument();
});

it('flags a missing primary question in the section header', async () => {
  setupRequests();
  await renderDesign();

  expect(await screen.findByText('Primary question not set')).toBeVisible();
  expect(screen.getByText('Not set')).toBeVisible();
  expect(await screen.findByRole('button', { name: 'Revise' })).toBeEnabled();
});

it.each([
  ['difference_from_control', 'Difference from the control'],
  ['best_condition', 'Best condition'],
] as const)(
  'names the declared question %s without the warning',
  async (primary_question, label) => {
    const current = { ...initial, document: { schema_version: 1, primary_question } };
    setupRequests({
      read: () => respond({ ...plan, current, revisions: [current], missing_declarations: [] }),
    });
    await renderDesign();

    expect(await screen.findByText(label)).toBeVisible();
    expect(screen.queryByText('Primary question not set')).not.toBeInTheDocument();
  }
);

it('sends the revised document and reason with the read ETag and an idempotency key', async () => {
  const { writes } = setupRequests();
  const { user, dialog } = await openRevision();
  expect(dialog.queryByRole('checkbox', { name: /Adopt version/ })).not.toBeInTheDocument();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'difference_from_control');
  await user.type(dialog.getByLabelText('Reason'), 'Compare the feed conditions with the control');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes()).toHaveLength(1);
  const [write] = writes();
  expect(JSON.parse(String(write?.body))).toEqual({
    document: { schema_version: 1, primary_question: 'difference_from_control' },
    reason: 'Compare the feed conditions with the control',
    change_reason: 'protocol_update',
  });
  const headers = new Headers(write?.headers);
  expect(headers.get('If-Match')).toBe('"experiment:ffffffff-1111-4222-8333-444444444444:4"');
  expect(headers.get('Idempotency-Key')).toMatch(/^ui-[\da-f-]{36}$/);
});

it.each([
  ['Two-factor interactions', 'two_factor_interactions'],
  ['Full quadratic', 'full_quadratic'],
])('defaults to the design suggestion and saves %s when selected', async (label, model) => {
  const { writes } = setupRequests();
  const { user, dialog } = await openRevision();
  const select = dialog.getByRole('combobox', { name: 'Effects model' });
  expect(select).toHaveDisplayValue('Main effects (suggested for screening)');
  expect(dialog.getByRole('button', { name: 'Save changes' })).toBeDisabled();

  await user.selectOptions(select, within(select).getByRole('option', { name: label }));
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));

  await waitFor(() => expect(writes()).toHaveLength(1));
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1, effects_model: model },
    change_reason: 'protocol_update',
  });
});

it.each([
  [503, 'Service unavailable', /The result could not be confirmed/],
  [409, { code: 'inputs_changed' }, 'The data changed. Retry the save.'],
] as const)('retries the same revision after a %s', async (status, detail, message) => {
  const write = vi
    .fn(revisionReceipt)
    .mockImplementationOnce(() => jsonResponse({ detail }, { status }));
  const { writes } = setupRequests({ write });
  const { user, dialog } = await openRevision();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'best_condition');
  await user.type(dialog.getByLabelText('Reason'), 'Use the original objective');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  expect(await dialog.findByText(message)).toBeVisible();
  expect(await dialog.findByRole('button', { name: 'Retry revision' })).toBeEnabled();

  await user.click(dialog.getByRole('button', { name: 'Close dialog' }));
  await user.click(screen.getByRole('button', { name: 'Revise' }));
  await user.click(screen.getByRole('button', { name: 'Retry revision' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

  expect(writes()).toHaveLength(2);
  const [first, retry] = writes();
  const originalHeaders = new Headers(first?.headers);
  const retryHeaders = new Headers(retry?.headers);
  expect(originalHeaders.get('Idempotency-Key')).toMatch(/^ui-[\da-f-]{36}$/);
  expect(retryHeaders.get('Idempotency-Key')).toBe(originalHeaders.get('Idempotency-Key'));
  expect(retryHeaders.get('If-Match')).toBe('"experiment:ffffffff-1111-4222-8333-444444444444:4"');
  expect(retry?.body).toBe(first?.body);
});

it('refreshes the plan after a save and uses the refreshed ETag for the next revision', async () => {
  const current: AnalysisPlanRevision = {
    ...initial,
    id: 'aaaaaaaa-1111-4222-8333-444444444444',
    revision: 2,
    cause: 'revision',
    first_use_operation: null,
    document: { schema_version: 1, primary_question: 'best_condition', constrain_candidates: true },
  };
  let saved = false;
  const { writes } = setupRequests({
    read: () =>
      saved
        ? respond(
            { ...plan, current, revisions: [current, initial], total: 2, missing_declarations: [] },
            '"experiment:ffffffff-1111-4222-8333-444444444444:5"'
          )
        : respond(plan),
    write: () => {
      saved = true;
      return revisionReceipt();
    },
  });
  const { user, dialog } = await openRevision();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'best_condition');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByText('Revision 2')).toBeVisible();
  expect(screen.getByText('Best condition')).toBeVisible();

  await user.click(screen.getByRole('button', { name: 'Revise' }));
  await user.selectOptions(screen.getByLabelText('Primary question'), 'difference_from_control');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes().map((request) => new Headers(request?.headers).get('If-Match'))).toEqual([
    '"experiment:ffffffff-1111-4222-8333-444444444444:4"',
    '"experiment:ffffffff-1111-4222-8333-444444444444:5"',
  ]);
});

it('requires a plan change and omits the declaration when the question is cleared', async () => {
  const current: AnalysisPlanRevision = {
    ...initial,
    document: { schema_version: 1, primary_question: 'best_condition' },
  };
  const { writes } = setupRequests({
    read: () => respond({ ...plan, current, revisions: [current], missing_declarations: [] }),
  });
  const { user, dialog } = await openRevision();
  const save = dialog.getByRole('button', { name: 'Save changes' });
  await user.type(dialog.getByLabelText('Reason'), 'Remove the original declaration');
  expect(save).toBeDisabled();
  await user.click(dialog.getByRole('checkbox', { name: 'Correction' }));
  await user.type(dialog.getByLabelText('Correction evidence'), 'Signed design record');
  expect(save).toBeDisabled();
  expect(writes()).toHaveLength(0);

  await user.selectOptions(dialog.getByLabelText('Primary question'), '');
  await user.click(dialog.getByRole('radio', { name: 'Correction' }));
  await user.click(save);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes()).toHaveLength(1);
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1 },
    reason: 'Remove the original declaration',
    correction: true,
    correction_evidence: 'Signed design record',
    change_reason: 'correction',
  });
});

it('requires nonblank correction evidence before sending the correction', async () => {
  const { writes } = setupRequests();
  const { user, dialog } = await openRevision();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'best_condition');
  await user.click(dialog.getByRole('checkbox', { name: 'Correction' }));
  const evidence = dialog.getByLabelText('Correction evidence');
  await user.type(evidence, '   ');
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  expect(dialog.getByText('Enter evidence for the correction.')).toBeVisible();
  expect(evidence).toHaveAttribute('aria-invalid', 'true');
  expect(writes()).toHaveLength(0);

  await user.clear(evidence);
  await user.type(evidence, 'Signed design record');
  await user.click(dialog.getByRole('radio', { name: 'Correction' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes()).toHaveLength(1);
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1, primary_question: 'best_condition' },
    correction: true,
    correction_evidence: 'Signed design record',
    change_reason: 'correction',
  });
});

it('offers the newer convention and sends its version when adopted', async () => {
  const { writes } = setupRequests({
    read: () => respond({ ...plan, current_convention_version: 3 }),
  });
  const { user, dialog } = await openRevision();
  await user.click(dialog.getByRole('checkbox', { name: 'Adopt version 3' }));
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByText('Version 2')).toBeVisible();
  expect(screen.getByText('Version 3 available')).toBeVisible();
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1 },
    convention_version: 3,
    change_reason: 'protocol_update',
  });
});

it('pages newest-first history with field changes, authorship, and the evidence for both badges', async () => {
  const current: AnalysisPlanRevision = {
    ...initial,
    id: 'aaaaaaaa-1111-4222-8333-444444444444',
    revision: 21,
    cause: 'revision',
    first_use_operation: null,
    document: { schema_version: 1, primary_question: 'best_condition' },
    changed_fields: [
      {
        path: '/document/primary_question',
        before: 'difference_from_control',
        after: 'best_condition',
      },
      { path: '/convention_version', before: 1, after: 2 },
      { path: '/document/constrain_candidates', before: false, after: true },
    ],
    after_results: true,
    results_evidence: {
      'bbbbbbbb-1111-4222-8333-444444444444': {
        effects_refusal: 'prepared_payload_too_large',
        result_count: 3,
        first_result_at: '2026-09-11T18:00:00Z',
      },
      'cccccccc-1111-4222-8333-444444444444': {
        effects_refusal: null,
        result_count: 5,
        first_result_at: '2026-09-10T18:00:00Z',
      },
    },
    correction: true,
    correction_evidence: 'Signed design record',
    reason: 'Use the original objective',
  };
  const earlier = Array.from({ length: 19 }, (_, index) => ({
    ...initial,
    id: `dddddddd-1111-4222-8333-${String(index).padStart(12, '0')}`,
    revision: 20 - index,
    cause: 'revision' as const,
    first_use_operation: null,
  }));
  const { reads } = setupRequests({
    read: (url) => {
      const offset = Number(url.searchParams.get('offset'));
      return respond({
        ...plan,
        current,
        offset,
        total: 21,
        missing_declarations: [],
        revisions: offset === 0 ? [current, ...earlier] : [initial],
      });
    },
  });
  const user = userEvent.setup();
  await renderDesign();

  const latest = await screen.findByText('Revision 21');
  const entry = within(latest.closest('li')!);
  expect(
    entry.getByText(/Effects before revision 21 unavailable · Result exceeded the size limit/)
  ).toBeVisible();
  expect(screen.getAllByRole('list')[0].firstElementChild).toContainElement(latest);
  expect(entry.getByText(/Alex · Revised/).querySelector('time')).toHaveAttribute(
    'datetime',
    '2026-09-12T18:00:00Z'
  );
  expect(
    entry.getByText('Primary question: Difference from the control → Best condition')
  ).toBeVisible();
  expect(entry.getByText('Convention version: 1 → 2')).toBeVisible();
  expect(entry.getByText('Constrain candidates by response limits: false → true')).toBeVisible();
  expect(entry.getByText('Revised after results were available')).toBeVisible();
  expect(entry.getByText('Correction')).toBeVisible();
  expect(entry.getByText('Correction evidence: Signed design record')).toBeVisible();
  expect(entry.getByText('Reason: Use the original objective')).toBeVisible();
  expect(
    entry.getByText(/2 responses with results · Earliest result/).querySelector('time')
  ).toHaveAttribute('datetime', '2026-09-10T18:00:00Z');

  const nav = within(screen.getByRole('navigation', { name: 'Analysis plan history pages' }));
  await user.click(nav.getByRole('button', { name: 'Next' }));
  expect(await screen.findByText(/Started by a factor edit/)).toBeVisible();
  expect(screen.queryByText('Revision 21')).not.toBeInTheDocument();
  expect(screen.getByText('Best condition')).toBeVisible();
  expect(reads().map((params) => [params.get('limit'), params.get('offset')])).toEqual([
    ['20', '0'],
    ['20', '20'],
  ]);
  await user.click(nav.getByRole('button', { name: 'Previous' }));
  expect(await screen.findByText('Revision 21')).toBeVisible();
});

function renderControlChange(
  before: AnalysisPlanRevision['control'],
  after: AnalysisPlanRevision['control']
) {
  const current: AnalysisPlanRevision = {
    ...initial,
    id: 'aaaaaaaa-1111-4222-8333-444444444444',
    revision: 2,
    cause: 'revision',
    first_use_operation: null,
    control: after,
    after_results: true,
    changed_fields: [{ path: '/control', before, after }],
  };
  setupRequests({
    read: () =>
      respond({
        ...plan,
        current,
        revisions: [current, { ...initial, control: before }],
        total: 2,
      }),
  });
  return renderDesign();
}

it('keeps the original control name and value when the control changes after results', async () => {
  const factor_id = 'bbbbbbbb-1111-4222-8333-444444444444';
  await renderControlChange(
    { status: 'identified', factors: [{ factor_id, factor_name: 'Dose', value: '2' }] },
    { status: 'identified', factors: [{ factor_id, factor_name: 'Amount', value: '10' }] }
  );

  expect(await screen.findByText('Amount = 10')).toBeVisible();
  const latest = within(screen.getByText('Revision 2').closest('li')!);
  expect(latest.getByText('Control: Dose = 2 → Amount = 10')).toBeVisible();
  expect(latest.getByText('Revised after results were available')).toBeVisible();
  const original = within(screen.getByText('Revision 1').closest('li')!);
  expect(original.getByText('Control: Dose = 2')).toBeVisible();
});

it('flags unresolved planned control values alongside known values', async () => {
  await renderControlChange(initial.control, {
    status: 'ambiguous',
    factors: [
      { factor_id: 'ph', factor_name: 'pH', value: '6.5' },
      { factor_id: 'feed', factor_name: 'Feed', value: null },
    ],
  });

  expect(
    await screen.findByText('Ambiguous · pH = 6.5, Feed (planned values missing or different)')
  ).toBeVisible();
});

it('distinguishes unrecorded controls on older revisions from a design without controls', async () => {
  await renderControlChange(null, initial.control);

  expect(await screen.findByText('No control')).toBeVisible();
  expect(screen.getByText('Control: Not recorded → No control')).toBeVisible();
  expect(screen.getByText('Control: Not recorded')).toBeVisible();
});

it('keeps history readable for a non-editable experiment without offering Revise', async () => {
  setupRequests();
  const closed = experimentFixture({ status: 'completed', editable: false });
  await renderDesign(closed);

  expect(await screen.findByText('Revision 1')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Revise' })).not.toBeInTheDocument();
});

it.each([
  ['viewer', true],
  ['scientist', false],
] as const)('hides Revise for a %s when design write availability is %s', async (role, canPlan) => {
  session.role = role;
  session.canPlan = canPlan;
  setupRequests();
  await renderDesign();

  expect(await screen.findByText('Revision 1')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Revise' })).not.toBeInTheDocument();
});

it('waits for a fresh read before offering Revise on a revisited Design tab', async () => {
  const refreshed = Promise.withResolvers<Response>();
  const read = vi.fn(() => refreshed.promise).mockResolvedValueOnce(respond(plan));
  const { reads } = setupRequests({ read });
  const { rerender } = await renderDesign();
  expect(await screen.findByRole('button', { name: 'Revise' })).toBeEnabled();

  rerender(design(experiment, false));
  rerender(design());
  await waitFor(() => expect(reads()).toHaveLength(2));
  expect(screen.getByText('Revision 1')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Revise' })).not.toBeInTheDocument();

  refreshed.resolve(respond(plan, '"experiment:ffffffff-1111-4222-8333-444444444444:5"'));
  expect(await screen.findByRole('button', { name: 'Revise' })).toBeEnabled();
});

it.each([
  [403, 'workspace_permission_denied', 'You do not have permission to revise this analysis plan.'],
  [409, 'experiment_not_editable', 'This experiment is not editable.'],
  [422, 'analysis_convention_version_not_current', /The available convention version changed/],
] as const)('shows the server refusal for %s %s in the dialog', async (status, code, message) => {
  setupRequests({ write: () => jsonResponse({ detail: { code } }, { status }) });
  const { user, dialog } = await openRevision();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'best_condition');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));

  expect(await dialog.findByText(message)).toBeVisible();
});

it('reloads on a stale ETag and requires review before another revision', async () => {
  let stale = false;
  const current: AnalysisPlanRevision = {
    ...initial,
    revision: 2,
    document: { schema_version: 1, primary_question: 'best_condition' },
  };
  const { reads, writes } = setupRequests({
    read: () =>
      stale
        ? respond(
            { ...plan, current, revisions: [current], missing_declarations: [] },
            '"experiment:ffffffff-1111-4222-8333-444444444444:5"'
          )
        : respond(plan),
    write: () => {
      stale = true;
      return jsonResponse({ detail: { code: 'precondition_failed' } }, { status: 412 });
    },
  });
  const { user, dialog } = await openRevision();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'difference_from_control');
  await user.click(dialog.getByRole('radio', { name: 'Protocol update' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));

  expect(
    await dialog.findByText('This experiment changed. Review the analysis plan and try again.')
  ).toBeVisible();
  expect(dialog.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  await waitFor(() => expect(dialog.getByRole('button', { name: 'Close dialog' })).toBeEnabled());
  await user.click(dialog.getByRole('button', { name: 'Close dialog' }));
  expect(await screen.findByText('Best condition')).toBeVisible();
  expect(reads()).toHaveLength(2);
  expect(writes()).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: 'Revise' }));
  expect(screen.getByLabelText('Primary question')).toHaveDisplayValue('Best condition');
});

it('requires a change reason and a note for Other before saving an analysis plan revision', async () => {
  const { writes } = setupRequests();
  const { user, dialog } = await openRevision();
  await user.selectOptions(dialog.getByLabelText('Primary question'), 'best_condition');
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  expect(await dialog.findByText('Select a change reason.')).toBeVisible();
  expect(writes()).toHaveLength(0);

  await user.click(dialog.getByRole('radio', { name: 'Other' }));
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  expect(await dialog.findByText('Enter a note when selecting Other.')).toBeVisible();
  expect(writes()).toHaveLength(0);

  await user.type(dialog.getByLabelText('Note (required)'), 'Adopted new screening design');
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes()).toHaveLength(1);
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({
    document: { schema_version: 1, primary_question: 'best_condition' },
    change_reason: 'other',
    change_reason_note: 'Adopted new screening design',
  });
});
