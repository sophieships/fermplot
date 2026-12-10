import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { renderPage } from '@/features/runs/__tests__/run-detail-page';
import type { RunDetail, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';

const runId = 'run-a';
const runUrl = `/runs/${runId}`;

const state = vi.hoisted(() => ({
  get: vi.fn<typeof runsAPI.get>(),
  getEvents: vi.fn<typeof runsAPI.getEvents>(),
  listAnalysisRuns: vi.fn(),
  growthSuggestion: vi.fn<typeof runsAPI.growthSuggestion>(),
}));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: state.get,
        getConditional: vi.fn<typeof runsAPI.getConditional>(async (id, _etag, config) => ({
          notModified: false,
          data: await state.get(id, config),
          etag: null,
        })),
        getEvents: state.getEvents,
        growthSuggestion: state.growthSuggestion,
        operationModes: vi
          .fn<typeof runsAPI.operationModes>()
          .mockResolvedValue([
            { code: 'fed_batch', label: 'Fed-batch', aliases: [], position: 2, retired_at: null },
          ]),
        getData: vi.fn<typeof runsAPI.getData>(() => new Promise(() => {})),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: {
        list: state.listAnalysisRuns,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: 'scientist' } },
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

function run(hasData = true): RunDetail {
  return runDetailFixture({
    id: runId,
    description: null,
    status: hasData ? RunStatus.COMPLETED : RunStatus.DRAFT,
    has_curated_generation: hasData,
  });
}

function renderOverview() {
  return renderPage(`${runUrl}?tab=overview`);
}

function analysisRun() {
  return {
    id: 'analysis-1',
    run_id: runId,
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    study_response: null,
    older_execution_count: 0,
    results: [],
    quality_filter: ['good', 'suspect'],
    warnings: null,
    status: 'completed',
    created_at: '2026-08-16T09:00:00Z',
    created_by: 'scientist',
  };
}

describe('run detail tab addressing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.get.mockResolvedValue(run());
    state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
    state.growthSuggestion.mockReturnValue(new Promise<never>(() => {}));
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [analysisRun()],
      total: 1,
      limit: 20,
      offset: 0,
      has_more: false,
    });
  });

  it('opens the tab named in the URL', async () => {
    await renderPage(`${runUrl}?tab=analysis`);

    expect(await screen.findByTestId('run-analysis-tab')).toBeInTheDocument();
    await waitFor(() =>
      expect(state.growthSuggestion).toHaveBeenCalledWith(
        runId,
        { metric_id: undefined, quality: 'good' },
        expect.anything()
      )
    );
  });

  it('opens a run with data on its charts', async () => {
    await renderPage(runUrl);

    expect(await screen.findByTestId('data-tab-skeleton')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Data' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('latest-analysis-summary')).not.toBeInTheDocument();
  });

  it('displays the dataset attribution on a public run', async () => {
    state.get.mockResolvedValue({
      ...run(),
      dataset_citation: {
        authors: ['Ada Chen'],
        title: 'Readings from a public experiment',
        year: 2022,
        publisher: 'Zenodo',
        doi: '10.5281/zenodo.12345',
        license: 'CC BY 4.0',
      },
    });
    await renderPage(runUrl);

    const link = await screen.findByRole('link', { name: '10.5281/zenodo.12345' });
    expect(link).toHaveAttribute('href', 'https://doi.org/10.5281/zenodo.12345');
    expect(link.closest('p')).toHaveTextContent(
      'Ada Chen (2022). Readings from a public experiment. Zenodo. 10.5281/zenodo.12345. CC BY 4.0.'
    );
  });

  it('opens a run without data on the overview', async () => {
    state.get.mockResolvedValue(run(false));
    await renderPage(runUrl);

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true');
  });

  it('opens the overview when the URL names it on a run with data', async () => {
    await renderOverview();

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.queryByTestId('data-tab-skeleton')).not.toBeInTheDocument();
  });

  it('falls back to the landing tab for a tab name it does not know', async () => {
    await renderPage(`${runUrl}?tab=not-a-tab`);

    expect(await screen.findByTestId('data-tab-skeleton')).toBeInTheDocument();
    expect(screen.queryByTestId('run-analysis-tab')).not.toBeInTheDocument();
  });

  it.each([
    [
      'names the overview in the URL when it is chosen on a run that opens on Data',
      runUrl,
      'Overview',
      `${runUrl}?tab=overview`,
    ],
    ['writes the selected tab into the URL', runUrl, 'Analysis', `${runUrl}?tab=analysis`],
    [
      'drops the tab parameter when the landing tab is selected',
      `${runUrl}?tab=analysis`,
      'Data',
      runUrl,
    ],
    [
      'keeps query parameters it does not own',
      `${runUrl}?foo=bar`,
      'Analysis',
      `${runUrl}?foo=bar&tab=analysis`,
    ],
  ])('%s', async (_case, url, tab, written) => {
    const { router } = await renderPage(url);
    await screen.findByTestId('run-detail-title');

    await userEvent.click(screen.getByRole('tab', { name: tab }));

    await waitFor(() => expect(router.state.location.href).toBe(written));
    expect(router.history.length).toBe(1);
  });

  it('switches the rendered panel when the URL changes', async () => {
    state.get.mockResolvedValue(run(false));
    const { router } = await renderPage(runUrl);
    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();

    await act(() => router.navigate({ href: `${runUrl}?tab=analysis` }));

    expect(await screen.findByTestId('run-analysis-tab')).toBeInTheDocument();
    expect(screen.queryByTestId('latest-analysis-summary')).not.toBeInTheDocument();

    await act(() => router.navigate({ href: runUrl }));

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.queryByTestId('run-analysis-tab')).not.toBeInTheDocument();
  });

  it('reads the events once for the tab count and the Events tab', async () => {
    state.getEvents.mockResolvedValue({
      run_id: runId,
      total: 1,
      events: [
        {
          id: 'event-1',
          event_type: 'Feed started',
          event_kind: 'unassigned',
          kind_origin: {
            kind: 'default_rule',
            rule_id: 'event_kind_from_label',
            version: 1,
            source_label: 'Feed started',
          },
          trigger: null,
          description: null,
          created_by: null,
          event_ts_utc: '2026-08-17T02:00:00Z',
          time_source: 'manual',
          created_at: '2026-08-17T02:00:00Z',
        },
      ],
    });
    await renderPage(`${runUrl}?tab=events`);

    expect(await screen.findByRole('cell', { name: 'Feed started' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Events 1' })).toBeInTheDocument();
    expect(state.getEvents).toHaveBeenCalledTimes(1);
  });

  it('summarizes the latest analysis on the overview and links to the tab', async () => {
    await renderOverview();

    const summary = await screen.findByTestId('latest-analysis-summary');
    await waitFor(() => expect(summary).toHaveTextContent('growth_rate'));
    expect(summary).toHaveTextContent('completed');
    expect(screen.getByTestId('open-analysis-tab')).toHaveAttribute(
      'href',
      `/runs/${runId}?tab=analysis`
    );
  });

  it('names a study response calculation by its method on the overview line', async () => {
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [
        {
          ...analysisRun(),
          analysis_type: 'scientific_scalar',
          method_version: 'min:v1',
          quality_filter: ['good'],
        },
      ],
      total: 1,
      limit: 1,
      offset: 0,
      has_more: false,
    });
    await renderOverview();

    const summary = await screen.findByTestId('latest-analysis-summary');
    await waitFor(() => expect(summary).toHaveTextContent('Study response: Minimum · completed'));
  });

  it('reads one analysis run for the overview line, not a page of them', async () => {
    await renderOverview();

    await screen.findByTestId('latest-analysis-summary');
    expect(state.listAnalysisRuns).toHaveBeenCalledWith({ run_id: runId, limit: 1, offset: 0 });
  });

  it('names a warning count on the overview line', async () => {
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [
        {
          ...analysisRun(),
          warnings: [{ code: 'missing_role', message: 'No product role.', detail: {} }],
        },
      ],
      total: 1,
      limit: 1,
      offset: 0,
      has_more: false,
    });
    await renderOverview();

    const summary = await screen.findByTestId('latest-analysis-summary');
    await waitFor(() => expect(summary).toHaveTextContent('1 warning'));
  });

  it('does not report a failed history read as "no analysis"', async () => {
    state.listAnalysisRuns.mockRejectedValue(new APIError(500, 'Server Error'));
    await renderOverview();

    const summary = await screen.findByTestId('latest-analysis-summary');
    await waitFor(() =>
      expect(summary).toHaveTextContent('The server could not complete that. Try again shortly.')
    );
    expect(summary).not.toHaveTextContent('No analysis yet');
    const before = state.listAnalysisRuns.mock.calls.length;
    await userEvent.setup().click(within(summary).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(state.listAnalysisRuns.mock.calls.length).toBeGreaterThan(before));
  });

  it('says so when the run has no analysis yet', async () => {
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    await renderOverview();

    expect(await screen.findByText('No analysis yet')).toBeInTheDocument();
  });
});

describe('run detail header', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
  });

  it('contains the run detail tabs in a mobile-safe scroll region', async () => {
    const longMetadataKey = 'sourcefilewithaverylongunbrokenmetadatakeythatmustwraponnarrowscreens';
    state.get.mockResolvedValue({
      ...run(),
      name: 'uploadedfermentationrunwithaverylongunbrokenfilenamethatmustwraponnarrowscreens',
      experiment_id: 'experimentwithaverylongunbrokenidentifierthatmustnotwidenthepage',
      metadata: {
        [longMetadataKey]: 'syntheticfermentationdataexportwithanextralongnameandnonaturalbreakcsv',
      },
    });
    await renderOverview();

    const page = await screen.findByTestId('run-detail-page');
    expect(page).not.toHaveClass('overflow-x-hidden');
    expect(screen.getByTestId('run-detail-title')).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    expect(screen.queryByTestId('run-detail-breadcrumb-page')).not.toBeInTheDocument();
    expect(document.querySelectorAll('[data-slot="breadcrumb"]')).toHaveLength(0);
    expect(screen.getByTestId('run-detail-experiment-summary')).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Provenance' }));
    expect(screen.getByText(new RegExp(`^${longMetadataKey}$`, 'i'))).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    const tabsScroll = await screen.findByTestId('run-detail-tabs-scroll');
    expect(tabsScroll).toHaveClass('overflow-x-auto');
    expect(tabsScroll.querySelector('[data-slot="tabs-list"]')).toHaveClass('w-max');
    for (const trigger of tabsScroll.querySelectorAll('[data-slot="tabs-trigger"]')) {
      expect(trigger).toHaveClass('flex-none');
    }
  });

  it('opens a comparison of this run from its Compare button', async () => {
    state.get.mockResolvedValue(run());
    const { router } = await renderPage(runUrl);

    await userEvent.click(await screen.findByTestId('compare-run-button'));

    await waitFor(() =>
      expect(router.state.location.href).toBe(`/analytics/compare?runs=${runId}`)
    );
  });
});

describe('run detail overview corpus details', () => {
  const CORPUS_METADATA = {
    program: 'Upstream',
    site: 'Basel',
    scale_l: 250,
    product: 'mAb-1',
    campaign: 'C-7',
    source_file: 'batch-17.csv',
  };

  beforeEach(() => {
    vi.clearAllMocks();
    state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
  });

  function detailEntries(): string[] {
    const terms = [...document.querySelectorAll('dt')];
    return terms.map((term) => `${term.textContent}: ${term.nextElementSibling?.textContent}`);
  }

  it('names each corpus field in the Details panel', async () => {
    state.get.mockResolvedValue({ ...run(), metadata: CORPUS_METADATA });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(
      expect.arrayContaining([
        'Program: Upstream',
        'Site: Basel',
        'Scale (L): 250',
        'Product: mAb-1',
        'Campaign: C-7',
      ])
    );
  });

  it('shows the organism and strain from the run fields, not from metadata', async () => {
    state.get.mockResolvedValue({
      ...run(),
      organism: {
        code: 'escherichia_coli',
        scientific_name: 'Escherichia coli',
        ncbi_taxonomy_id: 562,
      },
      strain: 'K-12',
      metadata: { ...CORPUS_METADATA, organism: 'E. coli' },
    });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    const entries = detailEntries();
    expect(entries).toEqual(expect.arrayContaining(['Organism: Escherichia coli', 'Strain: K-12']));
    expect(entries).not.toContain('Organism: E. coli');
    expect(screen.getByTestId('run-detail-facts')).toHaveTextContent('Escherichia coli K-12');
    expect(screen.queryByText('E. coli')).toBeNull();
  });

  it('dashes the organism and strain of a run that names none', async () => {
    state.get.mockResolvedValue({ ...run(), metadata: CORPUS_METADATA });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(expect.arrayContaining(['Organism: --', 'Strain: --']));
  });

  it('names the source file in the Details panel, and repeats nothing', async () => {
    state.get.mockResolvedValue({ ...run(), metadata: CORPUS_METADATA });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toContain('Source file: batch-17.csv');
    expect(screen.getAllByText('Program')).toHaveLength(1);
    expect(screen.queryByText('scale_l')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Provenance' })).toBeNull();
  });

  it('shows a simulated run as synthetic and keeps generator internals behind Provenance', async () => {
    state.get.mockResolvedValue({
      ...run(),
      operation_mode: 'fed_batch',
      metadata: {
        ...CORPUS_METADATA,
        synthetic: true,
        generator_revision: 'v4-mechanistic-6',
        operation_mode: 'fed_batch',
        seed: 1007,
        csv_sha256: 'c'.repeat(64),
        expected_demo_tags: ['pathology', 'investigate'],
      },
    });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    await screen.findByText('Fed-batch');
    expect(detailEntries()).toEqual(
      expect.arrayContaining(['Synthetic: Yes', 'Operation mode: Fed-batch'])
    );
    const provenance = screen.getByRole('button', { name: 'Provenance' });
    expect(provenance).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Generator revision')).toBeNull();
    expect(screen.queryByText('Seed')).toBeNull();
    expect(screen.queryByText('Expected demo tags')).toBeNull();
    expect(screen.queryByText('c'.repeat(64))).toBeNull();

    await userEvent.click(provenance);

    expect(detailEntries()).toEqual(
      expect.arrayContaining([
        'Generator revision: v4-mechanistic-6',
        'Seed: 1,007',
        'Csv sha256: ' + 'c'.repeat(64),
        'Expected demo tags: pathology, investigate',
      ])
    );
  });

  it('dashes a corpus field the run is missing', async () => {
    state.get.mockResolvedValue({
      ...run(),
      metadata: { program: 'Upstream', scale_l: 2 },
    });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(expect.arrayContaining(['Program: Upstream', 'Site: --']));
    expect(screen.queryByRole('button', { name: 'Provenance' })).toBeNull();
  });

  it('shows nothing at all for a run that carries no corpus fields', async () => {
    state.get.mockResolvedValue({ ...run(), metadata: { source_file: 'qa.csv' } });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    expect(screen.queryByText('Program')).toBeNull();
    expect(screen.queryByText('Scale (L)')).toBeNull();
    expect(screen.getByText('Source file')).toBeInTheDocument();
  });

  it('ignores a metadata value that is not text or a number', async () => {
    state.get.mockResolvedValue({
      ...run(),
      metadata: { program: 'Upstream', site: '  ', scale_l: { nested: true } },
    });
    await renderOverview();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(
      expect.arrayContaining(['Site: --', 'Scale (L): --', 'Program: Upstream'])
    );
  });
});
