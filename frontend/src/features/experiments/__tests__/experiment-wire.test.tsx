import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, assert, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { jsonResponse } from '@/__tests__/json-response';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { ValidationError } from '@/lib/api/errors';
import type { components } from '@/lib/api/generated/openapi';
import { downloadFile } from '@/lib/download';
import { ExperimentDesignExport } from '../components/experiment-design-export';
import { ExperimentDuplicate } from '../components/experiment-duplicate';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));
vi.mock('@/lib/download', () => ({ downloadFile: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

const experiment = experimentFixture({ experiment_type: 'optimization' });
const manifest: Awaited<ReturnType<typeof experimentActionsAPI.export>> = {
  schema_version: 1,
  representation: 'experiment_design',
  source: {
    kind: 'current',
    experiment_id: experiment.id,
    record_revision: '1',
    context_revision: '1',
    completion_snapshot_id: null,
  },
  selection: {
    mode: 'page',
    unit_ids: [],
    total_units: 0,
    selected_units: 0,
    limit: 50,
    offset: 0,
    has_more: false,
    include_retired: false,
  },
  context: {
    schema_version: 1,
    catalogue_epoch: '1',
    experiment: {
      id: experiment.id,
      name: 'Feed study',
      record_revision: '1',
      context_revision: '1',
    },
    design_units: [],
    conditions: [],
    factors: [],
    factor_versions: [],
    catalogue_units: [],
    runs: [],
  },
  response_manifest: { schema_version: 1, availability: 'responses_unavailable', responses: [] },
  completion: null,
};

function sourceUnit(sampleRole: string): PlannedUnit {
  return {
    id: 'eeeeeeee-1111-4222-8333-444444444444',
    current_run_id: null,
    label: 'Vessel A',
    position: 1,
    sample_role: sampleRole,
    design_role: 'factorial',
    replicate_kind: 'independent',
    block_label: null,
    replicate_group: null,
    placement: null,
    note: null,
    retired_at: null,
  };
}

it('confirms an unfamiliar duplicate receipt and sends one write after a second click', async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(async (_input, init) =>
    init?.method === 'POST'
      ? jsonResponse(
          {
            receipt_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
            idempotency_key: 'saved-follow-up',
            operation: 'experiment.duplicate',
            status_code: 201,
            committed_at: '2026-09-06T00:00:00Z',
            result: {
              kind: 'experiment_follow_up',
              id: experiment.id,
              record_revision: '1',
              context_revision: '1',
            },
          } satisfies components['schemas']['CommandReceiptRead'],
          { status: 201 }
        )
      : jsonResponse(
          {
            units: [],
            total: 0,
            limit: 200,
            offset: 0,
          } satisfies components['schemas']['UnitListResponse'],
          { headers: { ETag: '"experiment:ffffffff-1111-4222-8333-444444444444:1"' } }
        )
  );
  vi.stubGlobal('fetch', fetch);
  const { router } = await renderWithProviders(<ExperimentDuplicate experiment={experiment} />, {
    url: `/experiments/${experiment.id}`,
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
  await user.type(screen.getByLabelText('Follow-up name'), 'Next feed study');
  const submit = screen.getByRole('button', { name: 'Create planned follow-up' });
  await waitFor(() => expect(submit).toBeEnabled());
  await user.click(submit);
  expect(
    await screen.findByText('The action was saved. Open the experiment list to see the result.')
  ).toBeInTheDocument();
  expect(submit).toBeDisabled();
  await user.click(submit);

  expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  expect(router.state.location.href).toBe(`/experiments/${experiment.id}`);
});

it.each(['__proto__', 'reference'])(
  'blocks follow-up creation for source sample role %s',
  async (sampleRole) => {
    const fetch = vi.fn<typeof globalThis.fetch>().mockResolvedValueOnce(
      jsonResponse(
        {
          units: [sourceUnit(sampleRole)],
          total: 1,
          limit: 200,
          offset: 0,
        } satisfies components['schemas']['UnitListResponse'],
        { headers: { ETag: '"experiment:ffffffff-1111-4222-8333-444444444444:1"' } }
      )
    );
    vi.stubGlobal('fetch', fetch);
    await renderWithProviders(<ExperimentDuplicate experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
    await user.type(screen.getByLabelText('Follow-up name'), 'Next feed study');

    expect(await screen.findByText('Vessel A has an unknown sample role.')).toBeVisible();
    const submit = screen.getByRole('button', { name: 'Create planned follow-up' });
    expect(submit).toBeDisabled();
    await user.click(submit);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][1]?.method).toBe('GET');
  }
);

it.each(['__proto__', 'reference'])(
  'labels source sample role %s as unknown when choosing units explicitly',
  async (sampleRole) => {
    const list = () =>
      jsonResponse(
        {
          units: [sourceUnit(sampleRole)],
          total: 1,
          limit: 200,
          offset: 0,
        } satisfies components['schemas']['UnitListResponse'],
        { headers: { ETag: '"experiment:ffffffff-1111-4222-8333-444444444444:1"' } }
      );
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof globalThis.fetch>().mockImplementation(async () => list())
    );
    await renderWithProviders(<ExperimentDuplicate experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
    await user.click(screen.getByRole('radio', { name: 'Choose units explicitly' }));

    const picker = await screen.findByRole('region', { name: 'Select planned units' });
    expect(await within(picker).findByText('Order 1 · Unknown role')).toBeVisible();
  }
);

it.each([200, 204])(
  'refuses empty %i snapshot and export responses before download',
  async (status) => {
    const empty = () => new Response(null, { status, headers: { 'Content-Length': '0' } });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(empty()).mockResolvedValueOnce(empty()));

    await expect(
      experimentActionsAPI.snapshot(experiment.id, experiment.id, 0)
    ).rejects.toMatchObject({
      name: 'ValidationError',
      message: 'Response validation failed',
      errors: { issues: [expect.objectContaining({ path: [] })] },
    });

    const exportRequest = vi.spyOn(experimentActionsAPI, 'export');
    await renderWithProviders(<ExperimentDesignExport experimentId={experiment.id} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Export design' }));
    const download = screen.getByRole('button', { name: 'Download JSON' });
    await user.click(download);

    await expect(exportRequest.mock.results[0].value).rejects.toMatchObject({
      name: 'ValidationError',
      message: 'Response validation failed',
      errors: { issues: [expect.objectContaining({ path: [] })] },
    });
    expect(
      await screen.findByText(
        'Could not download the selected design. Review your selection and try again.'
      )
    ).toBeVisible();
    expect(download).toBeEnabled();
    expect(downloadFile).not.toHaveBeenCalled();
  }
);

it('rejects an unsupported design document version before starting a download', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValueOnce(jsonResponse({ ...manifest, schema_version: 2 }))
  );
  const exportRequest = vi.spyOn(experimentActionsAPI, 'export');
  await renderWithProviders(<ExperimentDesignExport experimentId={experiment.id} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export design' }));
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));

  await expect(exportRequest.mock.results[0].value).rejects.toBeInstanceOf(ValidationError);
  expect(
    await screen.findByText(
      'Could not download the selected design. Review your selection and try again.'
    )
  ).toBeInTheDocument();
  expect(downloadFile).not.toHaveBeenCalled();
});

it('downloads only the portable design document fields', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValueOnce(
      jsonResponse({
        ...manifest,
        unexpected_root: true,
        source: { ...manifest.source, unexpected_source: true },
        selection: { ...manifest.selection, unexpected_selection: true },
      })
    )
  );
  await renderWithProviders(<ExperimentDesignExport experimentId={experiment.id} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export design' }));
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));

  await waitFor(() => expect(downloadFile).toHaveBeenCalledTimes(1));
  const [blob] = vi.mocked(downloadFile).mock.calls[0];
  assert(blob instanceof Blob);
  const doc: typeof manifest = JSON.parse(await blob.text());
  expect(Object.keys(doc).sort()).toEqual([
    'completion',
    'context',
    'representation',
    'response_manifest',
    'schema_version',
    'selection',
    'source',
  ]);
  expect(Object.keys(doc.source).sort()).toEqual([
    'completion_snapshot_id',
    'context_revision',
    'experiment_id',
    'kind',
    'record_revision',
  ]);
  expect(Object.keys(doc.selection).sort()).toEqual([
    'has_more',
    'include_retired',
    'limit',
    'mode',
    'offset',
    'selected_units',
    'total_units',
    'unit_ids',
  ]);
});
