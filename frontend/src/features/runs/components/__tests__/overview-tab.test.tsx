import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { refusal } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import {
  ANALYSIS_RUNS,
  analysisPage,
  renderPage,
  serveRunPage,
} from '@/features/runs/__tests__/run-detail-page';
import { OverviewTab } from '@/features/runs/components/overview-tab';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { analysisRun } from './analysis-tab-fixtures';

const EXPERIMENT = '/api/experiments/{experiment_id}';
const experimentId = 'ffffffff-1111-4222-8333-444444444444';

/** Renders the whole run page, for facts the header repeats. */
async function renderRun(overrides: Partial<RunDetail> = {}) {
  const run = runDetailFixture(overrides);
  const api = serveRunPage(run);
  await renderPage(`/runs/${run.id}?tab=overview`, { auth: { role: 'scientist' } });
  await screen.findByTestId('run-detail-title');
  return api;
}

async function renderOverview(overrides: Partial<RunDetail>) {
  const run = runDetailFixture(overrides);
  serveRunPage(run);
  await renderApp(<OverviewTab run={run} />, { url: `/runs/${run.id}?tab=overview` });
}

describe('run times', () => {
  afterEach(() => vi.unstubAllEnvs());

  function renderTimes(timezone: string | null, viewerZone = 'America/Los_Angeles') {
    vi.stubEnv('TZ', viewerZone);
    return renderOverview({
      timezone,
      run_start_ts_utc: '2026-06-30T08:50:00Z',
      run_end_ts_utc: '2026-07-01T05:20:00Z',
    });
  }

  function timeValue(label: string) {
    return within(screen.getByText(label).parentElement as HTMLElement).getByRole('definition');
  }

  it('shows the run clock followed by your time when the zones differ', async () => {
    await renderTimes('America/New_York');

    expect(timeValue('Start time')).toHaveTextContent(
      /^30 Jun 2026, 04:50 GMT-4\s*30 Jun 2026, 01:50 GMT-7 \(your time\)$/
    );
    expect(timeValue('End time')).toHaveTextContent(
      /^1 Jul 2026, 01:20 GMT-4\s*30 Jun 2026, 22:20 GMT-7 \(your time\)$/
    );
  });

  it.each([
    ['the zones match', 'America/Los_Angeles'],
    ['the run has no zone', null],
    ['the browser rejects the run zone', 'Factory'],
  ])('shows one clock with an ISO hover title when %s', async (_case, timezone) => {
    await renderTimes(timezone);

    expect(timeValue('Start time')).toHaveTextContent(/^30 Jun 2026, 01:50 GMT-7$/);
    expect(timeValue('End time')).toHaveTextContent(/^30 Jun 2026, 22:20 GMT-7$/);
    expect(timeValue('Start time')).toHaveAttribute('title', '2026-06-30T01:50-07:00');
    expect(timeValue('End time')).toHaveAttribute('title', '2026-06-30T22:20-07:00');
    expect(screen.queryByText(/your time/)).not.toBeInTheDocument();
  });

  it('shows one clock when the run zone is an alias of the viewer zone', async () => {
    await renderTimes('US/Eastern', 'America/New_York');

    expect(timeValue('Start time')).toHaveTextContent(/^30 Jun 2026, 04:50 GMT-4$/);
    expect(timeValue('End time')).toHaveTextContent(/^1 Jul 2026, 01:20 GMT-4$/);
    expect(screen.queryByText(/your time/)).not.toBeInTheDocument();
  });
});

describe('run details', () => {
  const CORPUS_METADATA = {
    program: 'Upstream',
    site: 'Basel',
    scale_l: 250,
    product: 'mAb-1',
    campaign: 'C-7',
    source_file: 'batch-17.csv',
  };

  function detailEntries(): string[] {
    const terms = [...document.querySelectorAll('dt')];
    return terms.map((term) => `${term.textContent}: ${term.nextElementSibling?.textContent}`);
  }

  it('names each corpus field once, and the organism from the run instead of metadata', async () => {
    await renderRun({
      organism: {
        code: 'escherichia_coli',
        scientific_name: 'Escherichia coli',
        ncbi_taxonomy_id: 562,
      },
      strain: 'K-12',
      metadata: { ...CORPUS_METADATA, organism: 'E. coli' },
    });

    const entries = detailEntries();
    expect(entries).toEqual(
      expect.arrayContaining([
        'Program: Upstream',
        'Site: Basel',
        'Scale (L): 250',
        'Product: mAb-1',
        'Campaign: C-7',
        'Source file: batch-17.csv',
        'Organism: Escherichia coli',
        'Strain: K-12',
      ])
    );
    expect(screen.getAllByText('Program')).toHaveLength(1);
    expect(screen.queryByText('scale_l')).toBeNull();
    expect(screen.queryByText('E. coli')).toBeNull();
    expect(screen.getByTestId('run-detail-facts')).toHaveTextContent('Escherichia coli K-12');
  });

  it('dashes a field that is missing, blank, or neither text nor a number', async () => {
    await renderOverview({
      metadata: { program: 'Upstream', site: '  ', scale_l: { nested: true } },
    });

    expect(detailEntries()).toEqual(
      expect.arrayContaining([
        'Program: Upstream',
        'Site: --',
        'Scale (L): --',
        'Product: --',
        'Organism: --',
        'Strain: --',
      ])
    );
  });

  it('offers no Provenance when every metadata field is already in the details', async () => {
    await renderOverview({ metadata: CORPUS_METADATA });

    expect(detailEntries()).toContain('Source file: batch-17.csv');
    expect(screen.queryByRole('button', { name: 'Provenance' })).toBeNull();
  });

  it('shows no corpus rows for a run that carries no corpus fields', async () => {
    await renderOverview({ metadata: { source_file: 'qa.csv' } });

    expect(detailEntries()).toContain('Source file: qa.csv');
    expect(screen.queryByText('Program')).toBeNull();
    expect(screen.queryByText('Scale (L)')).toBeNull();
  });

  it('shows a simulated run as synthetic and keeps generator internals behind Provenance', async () => {
    await renderOverview({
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
        `Csv sha256: ${'c'.repeat(64)}`,
        'Expected demo tags: pathology, investigate',
      ])
    );
  });

  it('shows the full run name, its dataset citation and its upload under Provenance', async () => {
    const name = 'uploadedfermentationrunwithaverylongunbrokenfilename';
    const source = 'syntheticfermentationdataexportwithanextralongname.csv';
    await renderRun({
      name,
      metadata: { original_upload: source },
      dataset_citation: {
        authors: ['Ada Chen'],
        title: 'Readings from a public experiment',
        year: 2022,
        publisher: 'Zenodo',
        doi: '10.5281/zenodo.12345',
        license: 'CC BY 4.0',
      },
    });

    expect(screen.getByRole('heading', { name })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'breadcrumb' })).not.toBeInTheDocument();
    const link = screen.getByRole('link', { name: '10.5281/zenodo.12345' });
    expect(link).toHaveAttribute('href', 'https://doi.org/10.5281/zenodo.12345');
    expect(link.closest('p')).toHaveTextContent(
      'Ada Chen (2022). Readings from a public experiment. Zenodo. 10.5281/zenodo.12345. CC BY 4.0.'
    );

    await userEvent.click(screen.getByRole('button', { name: 'Provenance' }));
    expect(screen.getByText(source)).toBeInTheDocument();
  });
});

describe('latest analysis', () => {
  async function renderSummary(reply: ReturnType<typeof analysisPage> | Response) {
    const run = runDetailFixture();
    const api = serveRunPage(run);
    api.on('get', ANALYSIS_RUNS, reply);
    await renderApp(<OverviewTab run={run} />, { url: '/runs/run-1?tab=overview' });
    return { api, summary: await screen.findByTestId('latest-analysis-summary') };
  }

  it('reads one analysis run, summarizes it and links to the tab', async () => {
    const { api, summary } = await renderSummary(analysisPage(analysisRun()));

    await waitFor(() => expect(summary).toHaveTextContent('growth_rate'));
    expect(summary).toHaveTextContent('completed');
    expect(screen.getByTestId('open-analysis-tab')).toHaveAttribute(
      'href',
      '/runs/run-1?tab=analysis'
    );
    expect(Object.fromEntries(api.lastRequest('get', ANALYSIS_RUNS).query)).toEqual({
      run_id: 'run-1',
      limit: '1',
      offset: '0',
    });
  });

  it.each([
    [
      'names a study response calculation by its method',
      analysisPage(analysisRun({ analysis_type: 'scientific_scalar', method_version: 'min:v1' })),
      'Study response: Minimum · completed',
    ],
    [
      'counts the warnings',
      analysisPage(
        analysisRun({
          warnings: [{ code: 'missing_role', message: 'No product role.', detail: {} }],
        })
      ),
      '1 warning',
    ],
    ['says so when the run has no analysis yet', analysisPage(), 'No analysis yet'],
  ])('%s', async (_case, reply, shown) => {
    const { summary } = await renderSummary(reply);

    await waitFor(() => expect(summary).toHaveTextContent(shown));
  });

  it('does not report a failed history read as "no analysis"', async () => {
    const { api, summary } = await renderSummary(new Response('gateway', { status: 500 }));

    await waitFor(() =>
      expect(summary).toHaveTextContent('The server could not complete that. Try again shortly.')
    );
    expect(summary).not.toHaveTextContent('No analysis yet');
    api.on('get', ANALYSIS_RUNS, analysisPage(analysisRun()));

    await userEvent.click(within(summary).getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(summary).toHaveTextContent('growth_rate'));
  });
});

describe('experiment link', () => {
  const experiment = experimentFixture({ id: experimentId, name: 'Glucose feed screen' });

  async function expectExperimentLinks(label: string): Promise<void> {
    // Resolving the name replaces the anchor element, so each attempt queries it again.
    await waitFor(() => {
      const links = screen.getAllByTestId('run-detail-experiment-link');
      expect(links).toHaveLength(2);
      for (const link of links) {
        expect(link).toHaveTextContent(label);
        expect(link).not.toHaveTextContent(experimentId);
        expect(link).toHaveAttribute('href', `/experiments/${experimentId}`);
      }
    });
  }

  it.each([
    ['is still loading', () => new Promise<never>(() => {})],
    ['cannot be read', () => refusal(404, 'Not Found')],
    ['has a blank name', () => ({ ...experiment, name: '   ' })],
  ])('labels the link with the id prefix when the experiment %s', async (_case, reply) => {
    const run = runDetailFixture({ experiment_id: experimentId });
    const api = serveRunPage(run);
    api.on('get', EXPERIMENT, reply);
    await renderPage('/runs/run-1?tab=overview');

    await waitFor(() => expect(api.requestsTo('get', EXPERIMENT)).not.toHaveLength(0));
    await expectExperimentLinks('ffffffff');
  });

  it('labels both links with the experiment name from one read', async () => {
    const api = serveRunPage(runDetailFixture({ experiment_id: experimentId }));
    api.on('get', EXPERIMENT, experiment);
    await renderPage('/runs/run-1?tab=overview');

    await expectExperimentLinks('Glucose feed screen');
    expect(api.requestsTo('get', EXPERIMENT).map((request) => request.pathParams)).toEqual([
      { experiment_id: experimentId },
    ]);
  });

  it('reads no experiment for a run that belongs to none', async () => {
    const api = await renderRun({ experiment_id: null });

    expect(screen.queryByTestId('run-detail-experiment-link')).toBeNull();
    expect(api.requestsTo('get', EXPERIMENT)).toHaveLength(0);
  });
});
