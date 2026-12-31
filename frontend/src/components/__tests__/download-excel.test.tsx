import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { comparisonRequestFixture } from '@/__tests__/fixtures/run';
import { DownloadExcel } from '../download-excel';
import { ThemeProvider } from '../theme-provider';
import { Toaster } from '../ui/sonner';

it('explains where to get full online rows after a wide-only online download', async () => {
  const downloads = captureDownloads();
  stubApiFetch().on(
    'post',
    '/api/runs/export.xlsx',
    new Response('book', {
      headers: {
        'X-Export-Notice': 'Online tidy omitted. Download timeseries.csv from Export bundle.',
      },
    })
  );
  render(
    <ThemeProvider>
      <Toaster />
      <DownloadExcel selection={['run-1']} />
    </ThemeProvider>
  );
  await userEvent.click(screen.getByRole('button', { name: 'Download Excel' }));
  expect(await screen.findByText(/timeseries\.csv/)).toBeVisible();
  expect(downloads[0].filename).toBe('fermplot.xlsx');
});

it('sends the ordered meeting rows and full numeric values when Excel is requested', async () => {
  captureDownloads();
  const api = stubApiFetch();
  api.on('post', '/api/runs/export.xlsx', new Response('book'));
  const comparison = comparisonRequestFixture({ run_ids: ['run-a', 'run-b'] });
  const meeting = {
    run_ids: ['run-b', 'run-a'],
    headers: ['Run', 'Product'],
    rows: [
      ['B', 3.346123],
      ['A', 'No assay'],
    ],
  };
  render(<DownloadExcel selection={comparison} meeting={() => meeting} />);
  await userEvent.click(screen.getByRole('button', { name: 'Download Excel' }));
  expect(api.lastRequest('post', '/api/runs/export.xlsx').body).toEqual({ comparison, meeting });
});
