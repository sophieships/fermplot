import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { screeningImportsAPI } from '@/lib/api/endpoints/screening-imports';
import { APIError, NetworkError, TimeoutError, ValidationError } from '@/lib/api/errors';
import type { SessionOperation } from '@/lib/validation/capabilities.schema';
import { ScreeningPreviewReview } from '../components/screening-preview-review';
import { EMPTY_MAPPING_DRAFT } from '../lib/mapping-draft';
import ScreeningImportView from '../screening-import-view';
import { batch, ids, preview, result } from './fixtures';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';

const permitted = vi.hoisted(() => ({ current: new Set<string>() }));

vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));

vi.mock('@/lib/api/endpoints/screening-imports', () => ({
  screeningImportsAPI: { preview: vi.fn(), commit: vi.fn(), batch: vi.fn(), result: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/screening-imports')>);

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('@/lib/api/endpoints/response-input-discovery', () => ({
  responseInputAPI: { metrics: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>);
vi.mock('@/lib/api/endpoints/units', () => ({
  unitsAPI: { list: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>);
vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { get: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>);

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: (operation: SessionOperation) => permitted.current.has(operation),
    retains: (operation: SessionOperation) => permitted.current.has(operation),
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
    refresh: vi.fn(),
  }),
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
  }),
}));

const CULTURE_CSV = 'plate_key,well,sample_code,OD600\nP1,A01,s-1,0.4\nP1,A02,s-2,0.5\n';
const ASSAY_CSV =
  'sample_id,assay_plate_key,well,technical_replicate_id,Titre\nS-1,AP1,A01,r1,3\nS-1,AP1,A02,r2,4\n';

const OPTICAL_DENSITY = {
  id: ids.metric,
  code: 'od600',
  display_name: 'Optical density',
  measurement_category: 'offline_assay',
  default_unit_id: null,
  is_timeseries: false,
  is_active: true,
  is_reviewed: true,
  updated_at: '2026-09-01T00:00:00Z',
} as const;

/** Serves the catalogue the way the server does: one searched page, and chosen ids by exact id. */
async function serveCatalogue(catalogue: readonly (typeof OPTICAL_DENSITY | Record<string, unknown>)[]) {
  const { metricsAPI } = await import('@/lib/api/endpoints/metrics');
  const { responseInputAPI } = await import('@/lib/api/endpoints/response-input-discovery');
  const rows = catalogue as (typeof OPTICAL_DENSITY)[];
  vi.mocked(metricsAPI.list).mockImplementation(async (params) => {
    const term = params?.search?.toLowerCase();
    const matches = term
      ? rows.filter((metric) => metric.display_name.toLowerCase().includes(term))
      : rows;
    const offset = params?.offset ?? 0;
    return { metrics: matches.slice(offset, offset + (params?.limit ?? 50)), total: matches.length };
  });
  vi.mocked(responseInputAPI.metrics).mockImplementation(async (chosen) => ({
    metrics: rows.filter((metric) => chosen.includes(metric.id)),
    catalogue_epoch: '1',
  }) as never);
}

async function chooseMetric(user: ReturnType<typeof userEvent.setup>, header: string, name: string) {
  await user.click(await screen.findByLabelText(`Metric for ${header}`));
  await user.click(await screen.findByRole('option', { name: new RegExp(`^${name}`) }));
}

async function loadMetrics() {
  const { unitsAPI } = await import('@/lib/api/endpoints/units');
  await serveCatalogue([OPTICAL_DENSITY]);
  vi.mocked(unitsAPI.list).mockResolvedValue([
    {
      id: ids.unitOfMeasure,
      symbol: 'g/L',
      name: 'grams per litre',
      unit_type: 'concentration',
      base_unit_id: null,
    },
  ]);
}

function view() {
  return renderWithProviders(<ScreeningImportView experimentId={ids.experiment} />);
}

async function compose(csv: string, mode: string) {
  const user = userEvent.setup();
  await user.click(screen.getByRole('radio', { name: new RegExp(mode, 'i') }));
  await user.click(screen.getByRole('radio', { name: '96 wells' }));
  const file = new File([csv], 'plate.csv', { type: 'text/csv' });
  await user.upload(screen.getByLabelText('Plate file (CSV)'), file);
  const header = mode === 'Culture endpoint' ? 'OD600' : 'Titre';
  await chooseMetric(user, header, 'Optical density');
  return { user, file };
}

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-09-07T09:00:00Z'));
  vi.clearAllMocks();
  navigation.pathname = `/experiments/${ids.experiment}/imports`;
  permitted.current = new Set([
    'screening.imports.read',
    'screening.imports.preview',
    'screening.imports.commit',
  ]);
  await loadMetrics();
  const { experimentsAPI } = await import('@/lib/api/endpoints/experiments');
  vi.mocked(experimentsAPI.get).mockResolvedValue({ name: 'Screen A' } as never);
});

afterEach(() => vi.useRealTimers());

describe('screening import — availability', () => {
  it('offers nothing when the capability projects no screening operation', () => {
    permitted.current = new Set();
    view();
    expect(screen.getByTestId('screening-unavailable')).toBeInTheDocument();
    expect(screen.queryByTestId('screening-preview-submit')).toBeNull();
  });

  it('lets a reader read imports without offering to create one', () => {
    permitted.current = new Set(['screening.imports.read']);
    view();
    expect(screen.getByTestId('screening-preview-submit')).toBeDisabled();
    expect(screen.getByText(/read this experiment's imports but not create one/i)).toBeInTheDocument();
  });
});

describe('screening import — preview', () => {
  it('refuses to preview before the mode is chosen, rather than guessing one', async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByTestId('screening-preview-submit'));
    expect(screen.getByTestId('screening-local-error')).toHaveTextContent(
      'Choose which mode this file declares.'
    );
    expect(screeningImportsAPI.preview).not.toHaveBeenCalled();
  });

  it('sends the reviewed mapping with the file and shows what the preview found', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
    view();
    const { user, file } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    const [experimentId, form] = vi.mocked(screeningImportsAPI.preview).mock.calls[0];
    expect(experimentId).toBe(ids.experiment);
    expect(form.get('file')).toBe(file);
    expect(JSON.parse(form.get('mapping') as string)).toEqual({
      mode: 'culture_endpoint:v1',
      plate_format: '96',
      timezone: null,
      method: null,
      quality: 'good',
      columns: [{ column: 'OD600', measurement_type_id: ids.metric, unit_id: null }],
    });
    expect(screen.getByTestId('mapping-review')).toHaveTextContent('Optical density (od600)');
    expect(screen.getByTestId('mapping-review')).toHaveTextContent(
      'canonical unit of the metric'
    );
  });

  it('states the preview counts as terms with tabular values', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview({ row_count: 1200 }));
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    const facts = await screen.findByTestId('screening-preview');
    const label = within(facts).getByText('Importable rows');
    expect(label).toHaveRole('term');
    const rows = label.nextElementSibling;
    expect(rows).toHaveRole('definition');
    expect(rows).toHaveTextContent('1,200');
    expect(rows).toHaveClass('tabular-nums');
  });

  it('never offers a structural column of the chosen mode as a metric', async () => {
    view();
    const user = userEvent.setup();
    await user.click(screen.getByRole('radio', { name: /Culture endpoint/i }));
    await user.upload(
      screen.getByLabelText('Plate file (CSV)'),
      new File([CULTURE_CSV], 'plate.csv', { type: 'text/csv' })
    );
    await screen.findByLabelText('Metric for OD600');
    expect(screen.queryByLabelText('Metric for plate_key')).toBeNull();
    expect(screen.queryByLabelText('Metric for sample_code')).toBeNull();
    expect(screen.getByTestId('structural-columns')).toHaveTextContent(
      'plate_key, well, sample_code'
    );
  });

  it('reports a refused preview without pretending anything was written', async () => {
    vi.mocked(screeningImportsAPI.preview).mockRejectedValue(
      new APIError(413, 'Too Large', { detail: { code: 'screening_file_too_large' } })
    );
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    expect(await screen.findByTestId('screening-preview-failure')).toHaveTextContent(
      'over the 16 MiB screening import limit'
    );
    expect(screen.queryByTestId('screening-preview')).toBeNull();
  });
});

describe('screening import — commit', () => {
  it('blocks the commit while any problem stands and says the import is all or nothing', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(
      preview({
        problem_total: 137,
        problems: [
          {
            code: 'target_unit_bound',
            message: 'Row 5: the unit at P1/A01 already has an execution',
            row: 5,
            column: 'well',
            value: null,
          },
        ],
      })
    );
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    expect(screen.getByTestId('problem-total')).toHaveTextContent('137');
    expect(screen.getByTestId('problem-total')).toHaveTextContent('The first 100 are listed');
    expect(screen.getByTestId('screening-commit')).toBeDisabled();
    expect(screen.getByTestId('commit-block')).toHaveTextContent('all or nothing');
    await user.click(screen.getByTestId('screening-commit'));
    expect(screeningImportsAPI.commit).not.toHaveBeenCalled();
  });

  it('admits one publication and takes the reader to the durable batch', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
    vi.mocked(screeningImportsAPI.commit).mockResolvedValue(batch());
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch());
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    await user.click(screen.getByTestId('screening-commit'));
    await waitFor(() => expect(screeningImportsAPI.commit).toHaveBeenCalledTimes(1));
    const [batchId, body, key] = vi.mocked(screeningImportsAPI.commit).mock.calls[0];
    expect(batchId).toBe(ids.batch);
    expect(body).toEqual({
      mode: 'culture_endpoint:v1',
      manifest_digest: preview().manifest_digest,
      expected_record_revision: '7',
      expected_context_revision: '3',
    });
    expect(key).toMatch(/^ui-/);
    expect(navigation.replace).toHaveBeenCalledWith(
      `/experiments/${ids.experiment}/imports?batch=${ids.batch}`
    );
  });

  it('replays an uncertain commit under the same key rather than admitting a second', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
    vi.mocked(screeningImportsAPI.commit)
      .mockRejectedValueOnce(new NetworkError('offline'))
      .mockResolvedValue(batch());
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch());
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    await user.click(screen.getByTestId('screening-commit'));
    const replay = await screen.findByRole('button', { name: 'Send the same commit again' });
    expect(screen.getByText(/may or may not have been admitted/i)).toBeInTheDocument();
    vi.setSystemTime(new Date('2026-09-07T11:00:00Z'));
    await user.click(replay);
    await waitFor(() => expect(screeningImportsAPI.commit).toHaveBeenCalledTimes(2));
    const [firstCall, secondCall] = vi.mocked(screeningImportsAPI.commit).mock.calls;
    expect(secondCall[2]).toBe(firstCall[2]);
    expect(secondCall[1]).toEqual(firstCall[1]);
  });

  it('names the study revision the server reports when the commit is stale', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
    vi.mocked(screeningImportsAPI.commit).mockRejectedValue(
      new APIError(412, 'Precondition Failed', {
        detail: { code: 'precondition_failed', current_record_revision: '9' },
      })
    );
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    await user.click(screen.getByTestId('screening-commit'));
    expect(
      await screen.findByText(
        'The experiment changed since this preview. Preview the file again against the experiment as it stands.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Send the same commit again' })).toBeNull();
  });
});

describe('screening import — assay lineage', () => {
  it('shows each well as a sample and replicate once the parser agrees with this reading', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(
      preview({ mode: 'sample_assay:v1', plate: [], row_count: 2 })
    );
    view();
    const { user } = await compose(ASSAY_CSV, 'Sample assay');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    expect(screen.getByTestId('plate-cell-AP1-A01')).toHaveAttribute(
      'data-well-text',
      'sample S-1, technical replicate r1'
    );
    expect(screen.queryByRole('link', { name: /run/i })).toBeNull();
  });

  it('withholds the local lineage when this reading disagrees with the parser', async () => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(
      preview({ mode: 'sample_assay:v1', plate: [], row_count: 1 })
    );
    view();
    const { user } = await compose(ASSAY_CSV, 'Sample assay');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    expect(screen.getByTestId('assay-plate-unavailable')).toBeInTheDocument();
    expect(screen.queryByTestId('plate-cell-AP1-A01')).toBeNull();
  });
});

describe('screening import — recovery', () => {
  it('reads the batch a reloaded URL names, without any preview in hand', async () => {
    navigation.search = `batch=${ids.batch}`;
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch({ state: 'running' }));
    view();
    expect(await screen.findByTestId('batch-state-text')).toHaveTextContent(
      'A refusal leaves no partial experiment'
    );
    expect(screeningImportsAPI.batch).toHaveBeenCalledWith(ids.batch, expect.anything());
    expect(screen.queryByTestId('screening-preview-submit')).toBeNull();
  });

  it('ignores a batch id that is not a batch id', async () => {
    navigation.search = 'batch=not-a-uuid';
    view();
    expect(screen.getByTestId('screening-preview-submit')).toBeInTheDocument();
    expect(screeningImportsAPI.batch).not.toHaveBeenCalled();
  });

  it('says what a failed publication did not write', async () => {
    navigation.search = `batch=${ids.batch}`;
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(
      batch({ state: 'failed', failure_code: 'targets_changed' })
    );
    view();
    expect(await screen.findByTestId('batch-failure')).toHaveTextContent('Nothing was written');
    expect(screen.getByTestId('batch-state-text')).toHaveTextContent(
      'Nothing from this batch was written'
    );
  });

  it('reports the permanent manifest of a published culture import', async () => {
    navigation.search = `batch=${ids.batch}`;
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(
      batch({ state: 'published', published_at: '2026-09-06T10:02:00Z', result_digest: 'd'.repeat(64) })
    );
    vi.mocked(screeningImportsAPI.result).mockResolvedValue(result());
    view();
    const heading = await screen.findByRole('heading', { name: 'What this import wrote' });
    const section = heading.closest('section') as HTMLElement;
    expect(within(section).getByText('Runs created').nextElementSibling).toHaveTextContent('2');
    expect(within(section).getByText('The batch was added to the experiment.')).toBeInTheDocument();
    expect(
      within(section)
        .getAllByRole('row')
        .map((row) => row.textContent)
    ).toEqual(['RowPlateWell', '2P1A01']);
  });

  it('never counts an assay import as runs it did not create', async () => {
    navigation.search = `batch=${ids.batch}`;
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(
      batch({ mode: 'sample_assay:v1', state: 'published', published_at: '2026-09-06T10:02:00Z' })
    );
    vi.mocked(screeningImportsAPI.result).mockResolvedValue(
      result({
        mode: 'sample_assay:v1',
        study: {},
        counts: {
          rows: 4,
          runs_created: 0,
          runs_affected: 1,
          samples: 2,
          acquisitions: 4,
          assay_results: 8,
        },
      })
    );
    view();
    const heading = await screen.findByRole('heading', { name: 'What this import wrote' });
    const section = heading.closest('section') as HTMLElement;
    expect(within(section).getByText('Runs created').nextElementSibling).toHaveTextContent('0');
    expect(within(section).getByText('Acquisitions').nextElementSibling).toHaveTextContent('4');
  });
});

it('submits file B with B lineage when equal-sized file A finishes reading last', async () => {
  vi.mocked(screeningImportsAPI.preview).mockResolvedValue(
    preview({ mode: 'sample_assay:v1', plate: [], row_count: 2 })
  );
  const user = userEvent.setup();
  view();
  await user.click(screen.getByRole('radio', { name: /Sample assay/i }));
  await user.click(screen.getByRole('radio', { name: '96 wells' }));
  let finishA!: (text: string) => void;
  let finishB!: (text: string) => void;
  const fileA = new File([ASSAY_CSV], 'A.csv', { type: 'text/csv' });
  const fileB = new File([ASSAY_CSV], 'B.csv', { type: 'text/csv' });
  vi.spyOn(fileA, 'text').mockReturnValue(new Promise((resolve) => { finishA = resolve; }));
  vi.spyOn(fileB, 'text').mockReturnValue(new Promise((resolve) => { finishB = resolve; }));
  await user.upload(screen.getByLabelText('Plate file (CSV)'), fileA);
  await user.upload(screen.getByLabelText('Plate file (CSV)'), fileB);
  expect(screen.getByTestId('screening-preview-submit')).toBeDisabled();
  await act(async () => finishB(ASSAY_CSV.replaceAll('S-1', 'S-B')));
  await chooseMetric(user, 'Titre', 'Optical density');
  await act(async () => finishA(ASSAY_CSV.replaceAll('S-1', 'S-A')));
  await user.click(screen.getByTestId('screening-preview-submit'));
  await screen.findByTestId('screening-preview');
  expect(vi.mocked(screeningImportsAPI.preview).mock.calls[0][1].get('file')).toBe(fileB);
  expect(screen.getByTestId('plate-cell-AP1-A01')).toHaveAttribute(
    'data-well-text', 'sample S-B, technical replicate r1'
  );
});

it('names a column mapped to the 51st metric in the review', async () => {
  const { metricsAPI } = await import('@/lib/api/endpoints/metrics');
  await serveCatalogue([
    ...Array.from({ length: 50 }, (_, index) => ({
      ...OPTICAL_DENSITY,
      id: `00000000-0000-4000-8000-0000000000${String(index).padStart(2, '0')}`,
      code: `analyte-${index + 1}`,
      display_name: `Analyte ${String(index + 1).padStart(3, '0')}`,
    })),
    { ...OPTICAL_DENSITY, id: ids.unitOfMeasure, code: 'titre', display_name: 'Titre' },
  ]);
  vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
  view();
  const user = userEvent.setup();
  await user.click(screen.getByRole('radio', { name: /Culture endpoint/i }));
  await user.click(screen.getByRole('radio', { name: '96 wells' }));
  await user.upload(screen.getByLabelText('Plate file (CSV)'), new File([CULTURE_CSV], 'plate.csv'));
  await user.click(await screen.findByLabelText('Metric for OD600'));
  expect(within(await screen.findByRole('listbox')).getAllByRole('option')).toHaveLength(50);
  expect(screen.queryByRole('option', { name: /^Titre/ })).toBeNull();
  await user.type(screen.getByLabelText('Search metrics'), 'Titre');
  // The search settles on wall-clock time, which this suite holds still.
  vi.setSystemTime(new Date('2026-09-07T09:00:01Z'));
  await user.click(await screen.findByRole('option', { name: /^Titre/ }));
  expect(metricsAPI.list).toHaveBeenCalledWith(
    expect.objectContaining({ search: 'Titre', offset: 0 }), expect.anything()
  );
  expect(screen.getByLabelText('Metric for OD600')).toHaveTextContent('Titre (titre)');
  await user.click(screen.getByTestId('screening-preview-submit'));
  await screen.findByTestId('screening-preview');
  expect(screen.getByTestId('mapping-review')).toHaveTextContent('Titre (titre)');
  expect(screen.getByTestId('mapping-review')).not.toHaveTextContent(ids.unitOfMeasure);
});

it('keeps each column selection through separate metric searches and clears one', async () => {
  const titre = { ...OPTICAL_DENSITY, id: ids.unitOfMeasure, code: 'titre', display_name: 'Titre' };
  await serveCatalogue([OPTICAL_DENSITY, titre]);
  vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
  view();
  const user = userEvent.setup();
  await user.click(screen.getByRole('radio', { name: /Culture endpoint/i }));
  await user.click(screen.getByRole('radio', { name: '96 wells' }));
  await user.upload(screen.getByLabelText('Plate file (CSV)'), new File([
    'plate_key,well,sample_code,OD600,Titre,Yield\nP1,A01,s-1,0.4,3,7\n',
  ], 'plate.csv'));
  await chooseMetric(user, 'OD600', 'Optical density');
  await user.click(screen.getByLabelText('Metric for Titre'));
  await user.type(screen.getByLabelText('Search metrics'), 'Titre');
  await user.click(await screen.findByRole('option', { name: /^Titre/ }));
  await chooseMetric(user, 'Yield', 'Titre');
  expect(screen.getByLabelText('Metric for OD600')).toHaveTextContent('Optical density (od600)');
  expect(screen.getByLabelText('Metric for Titre')).toHaveTextContent('Titre (titre)');
  await user.click(screen.getByRole('button', { name: 'Do not import Yield' }));
  expect(screen.getByLabelText('Metric for Yield')).toHaveTextContent('Not imported');
  await user.click(screen.getByTestId('screening-preview-submit'));
  await screen.findByTestId('screening-preview');
  const mapping = JSON.parse(vi.mocked(screeningImportsAPI.preview).mock.calls[0][1].get('mapping') as string);
  expect(mapping.columns).toEqual([
    { column: 'OD600', measurement_type_id: ids.metric, unit_id: null },
    { column: 'Titre', measurement_type_id: ids.unitOfMeasure, unit_id: null },
  ]);
});

it.each(['queued', 'running', 'published', 'failed'] as const)(
  'recovers a repeat preview of a %s batch through its durable URL', async (state) => {
    vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview({ state }));
    vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch({ state }));
    vi.mocked(screeningImportsAPI.result).mockResolvedValue(result());
    view();
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('batch-state-text');
    expect(navigation.replace).toHaveBeenCalledWith(`/experiments/${ids.experiment}/imports?batch=${ids.batch}`);
    expect(screen.queryByTestId('screening-commit')).toBeNull();
    if (state === 'published') expect(await screen.findByText('What this import wrote')).toBeVisible();
  }
);

it.each([
  ['transport', new NetworkError('offline'), 'The preview could not be verified.'],
  ['server', new APIError(500, 'Server Error'), 'The preview could not be verified.'],
  ['decoding', new ValidationError('invalid', []), 'The preview could not be verified.'],
  ['stale', new APIError(412, 'Stale'), 'The experiment changed while previewing.'],
  ['busy', new APIError(409, 'Busy', { detail: { code: 'command_busy' } }), 'Another command is still running'],
  ['denied', new APIError(403, 'Forbidden'), 'Preview access is unavailable.'],
])('explains a %s preview failure with preview-specific retry text', async (_kind, error, message) => {
  vi.mocked(screeningImportsAPI.preview).mockRejectedValue(error);
  view();
  const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
  await user.click(screen.getByTestId('screening-preview-submit'));
  const failure = await screen.findByTestId('screening-preview-failure');
  expect(failure).toHaveTextContent(message as string);
  expect(failure).toHaveTextContent(/retry the preview/i);
  expect(screen.queryByText(/may or may not have been admitted/)).toBeNull();
});

it.each(['mutation', 'URL'] as const)('invalidates published science observed through %s', async (source) => {
  const client = createTestQueryClient();
  const affected = [
    ['experiment', 'person:workspace', ids.experiment, 'design'],
    ['experiment', 'person:workspace', ids.experiment, 'runs'],
    ['experiment', 'person:workspace', ids.experiment, 'matrix'],
    ['experiments', 'person:workspace', 'list', {}],
    ['run-data', 'person:workspace', ids.run, '0'],
    ['analysis', 'person:workspace', ids.run, 'derived'],
    ['run-assay-count', 'person:workspace', ids.run],
  ];
  const untouched = [
    ['experiment', 'other:workspace', ids.experiment],
    ['run-data', 'other:workspace', ids.run],
    ['run-data', 'person:workspace', 'unrelated-run'],
    ['experiment', 'person:workspace', 'unrelated-study'],
  ];
  for (const key of [...affected, ...untouched]) client.setQueryData(key, { revision: '0' });
  vi.mocked(screeningImportsAPI.result).mockResolvedValue(result());
  vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch({ state: 'published' }));
  vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
  vi.mocked(screeningImportsAPI.commit).mockResolvedValue(batch({ state: 'published' }));
  if (source === 'URL') navigation.search = `batch=${ids.batch}`;
  renderWithProviders(<QueryClientProvider client={client}>
    <ScreeningImportView experimentId={ids.experiment} />
  </QueryClientProvider>);
  if (source === 'mutation') {
    const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
    await user.click(screen.getByTestId('screening-preview-submit'));
    await screen.findByTestId('screening-preview');
    expect(affected.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual(affected.map(() => false));
    await user.click(screen.getByTestId('screening-commit'));
  }
  await waitFor(() => expect(affected.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual(affected.map(() => true)));
  expect(untouched.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual(untouched.map(() => false));
});

it('blocks dispatch and explains losing only commit permission after preview', async () => {
  vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
  const rendered = view();
  const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
  await user.click(screen.getByTestId('screening-preview-submit'));
  const button = await screen.findByTestId('screening-commit');
  expect(button).toBeEnabled();
  permitted.current.delete('screening.imports.commit');
  fireEvent.click(button);
  expect(screeningImportsAPI.commit).not.toHaveBeenCalled();
  rendered.rerender(<ScreeningImportView experimentId={ids.experiment} />);
  expect(button).toBeDisabled();
  expect(button).toHaveAccessibleDescription('Committing screening imports is unavailable in this workspace.');
  expect(screen.getByTestId('screening-preview')).toBeVisible();
});

it.each([
  ['timeout', new TimeoutError('timed out', 1000), false],
  ['server', new APIError(500, 'Server Error'), false],
  ['decoding', new ValidationError('invalid', []), false],
  ['access', new APIError(403, 'Forbidden'), true],
  ['not found', new APIError(404, 'Not Found'), true],
] as const)('distinguishes a %s recovery failure and retries current state', async (_kind, error, unavailable) => {
  navigation.search = `batch=${ids.batch}`;
  vi.mocked(screeningImportsAPI.batch).mockRejectedValue(error);
  const client = createTestQueryClient();
  client.setQueryData(['screening-import', 'person:workspace', ids.batch], batch({ state: 'running' }));
  renderWithProviders(<QueryClientProvider client={client}><ScreeningImportView experimentId={ids.experiment} /></QueryClientProvider>);
  const message = unavailable ? 'This import is unavailable in this workspace.'
    : 'The current import state could not be verified. Retry to read its current status.';
  expect(await screen.findByText(message, {}, { timeout: 3000 })).toBeVisible();
  expect(screen.queryByTestId('batch-state-text')).toBeNull();
  vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch({ state: 'queued' }));
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByTestId('batch-state-text')).toHaveTextContent('Waiting for a worker.');
});

it('disables an idle mounted preview exactly when its deadline passes', async () => {
  vi.useRealTimers();
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] });
  vi.setSystemTime(new Date('2026-09-07T09:59:59Z'));
  renderWithProviders(<ScreeningPreviewReview preview={preview()} draft={EMPTY_MAPPING_DRAFT}
    read={null} metricNames={{}} unitNames={{}} busy={false} replaying={false} failure={null}
    commitUnavailable={null} onCommit={vi.fn()} onDiscard={vi.fn()} />);
  expect(screen.getByTestId('screening-commit')).toBeEnabled();
  await act(async () => vi.advanceTimersByTime(1000));
  expect(screen.getByTestId('screening-commit')).toBeDisabled();
  expect(screen.getByTestId('commit-block')).toHaveTextContent('This preview expired.');
});

it('rechecks expiry at dispatch before the scheduled render runs', async () => {
  vi.mocked(screeningImportsAPI.preview).mockResolvedValue(preview());
  view();
  const { user } = await compose(CULTURE_CSV, 'Culture endpoint');
  await user.click(screen.getByTestId('screening-preview-submit'));
  const button = await screen.findByTestId('screening-commit');
  vi.setSystemTime(new Date('2026-09-07T10:00:00Z'));
  fireEvent.click(button);
  expect(screeningImportsAPI.commit).not.toHaveBeenCalled();
});

it('links a mismatched recovery batch to its actual study', async () => {
  navigation.search = `batch=${ids.batch}`;
  vi.mocked(screeningImportsAPI.batch).mockResolvedValue(batch({ experiment_id: ids.unit, state: 'running' }));
  view();
  expect(await screen.findByRole('link', { name: 'Open this import in its experiment' })).toHaveAttribute(
    'href', `/experiments/${ids.unit}/imports?batch=${ids.batch}`
  );
  expect(screen.queryByTestId('batch-state-text')).toBeNull();
});
