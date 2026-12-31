import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { stubApiFetch } from '@/__tests__/fetch-stub';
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
