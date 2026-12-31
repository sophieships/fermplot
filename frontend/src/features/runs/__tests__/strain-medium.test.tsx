import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { emptyRunFacets } from '@/__tests__/fixtures/run';
import { preloadRunsTable } from './runs-table-preload';
import { FACETS, RUNS, renderRuns, runNamed, serveRuns } from './runs-view-fixtures';

preloadRunsTable();

it('keeps spelling counts available while combining sets and reopening a sorted filter', async () => {
  const api = serveRuns(
    runNamed('Batch', {
      strain: 'MG1655',
      medium: 'M_9%',
      experiment_name: 'Screen 4',
    })
  );
  const field = (...values: string[]) => ({
    buckets: values.map((value, index) => ({ value, count: index + 1 })),
    missing_count: 0,
  });
  api.on('get', FACETS, {
    total: 3,
    facets: {
      ...emptyRunFacets,
      strain: field('MG1655', 'K-12 MG1655'),
      medium: field('M_9%', 'Rich'),
    },
  });
  const { router, unmount } = await renderRuns('site=West');
  const user = userEvent.setup();
  async function choose(name: string, values: RegExp[]) {
    await user.click(await screen.findByRole('button', { name: 'Filter' }));
    await user.click(await screen.findByRole('option', { name }));
    for (const value of values) {
      await user.click(await screen.findByRole('option', { name: value }));
    }
    await user.click(screen.getByRole('button', { name: 'Done' }));
  }
  await choose('Strain', [/^MG1655\s*1$/, /^K-12 MG1655\s*2$/]);
  await choose('Medium', [/^M_9%/, /^Rich/]);
  expect(api.lastRequest('get', FACETS).query.toString()).toBe('site=West');
  const query = () =>
    api
      .requestsTo('get', RUNS)
      .filter(({ query }) => query.get('limit') === '50')
      .at(-1)!.query;
  await waitFor(() => expect(query().get('strain_medium_match')).toBe('and'));
  await user.selectOptions(screen.getByLabelText('Match strain and medium'), 'or');
  await user.click(screen.getByRole('button', { name: 'Experiment' }));
  await waitFor(() => expect(router.state.location.href).toContain('sort=experiment_name'));
  const url = router.state.location.searchStr.slice(1);
  unmount();
  await renderRuns(url);
  expect(await screen.findByRole('cell', { name: 'Screen 4' })).toBeInTheDocument();
  expect(screen.getByRole('cell', { name: 'MG1655' })).toBeInTheDocument();
  expect(screen.getByRole('cell', { name: 'M_9%' })).toBeInTheDocument();
  expect(screen.getByLabelText('Match strain and medium')).toHaveValue('or');
  expect(query().getAll('strain')).toEqual(['MG1655', 'K-12 MG1655']);
  expect(query().getAll('medium')).toEqual(['M_9%', 'Rich']);
  expect(query().get('strain_medium_match')).toBe('or');
  expect(query().get('sort')).toBe('experiment_name');
});
