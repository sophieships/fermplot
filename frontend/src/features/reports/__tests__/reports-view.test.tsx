import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { inTurn, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { ReportPublicationDetail } from '@/lib/api/endpoints/reports';
import ReportsView from '../reports-view';
import { unavailable } from './report-api-stub';
import { reportDetail } from './report-test-fixtures';

const REPORTS = '/api/report-publications';
const page = (
  items: ReportPublicationDetail['publication'][],
  next_cursor: string | null = null
) => ({
  schema_version: 1 as const,
  items,
  next_cursor,
});
let api: ReturnType<typeof stubApiFetch>;

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', REPORTS, page([]));
});

it('retries only the next page when loading more fails', async () => {
  const edition = reportDetail().publication;
  const next = { ...edition, id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', edition_number: 2 };
  api.on('get', REPORTS, inTurn(page([edition], 'cursor-page-2'), unavailable(), page([next])));
  const user = userEvent.setup();
  await renderWithProviders(<ReportsView />);
  await user.click(await screen.findByRole('button', { name: 'Load more reports' }));
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.getAllByRole('row')).toHaveLength(3));
  expect(api.lastRequest('get', REPORTS).query.get('cursor')).toBe('cursor-page-2');
});

it('pages by the returned cursor, with board, publisher, time and source status in separate columns', async () => {
  const edition = reportDetail({ source_state: 'newer', reasons: ['run_changed'] }).publication;
  const next = { ...edition, id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', edition_number: 2 };
  api.on('get', REPORTS, inTurn(page([edition], 'cursor-page-2'), page([next])));
  await renderWithProviders(<ReportsView />);
  const link = await screen.findByRole('link', { name: 'Titer study, edition 1 · edition 1' });
  expect(link).not.toHaveTextContent('Sources newer');
  expect(screen.getByRole('columnheader', { name: 'Source status' })).toBeInTheDocument();
  const cells = within(screen.getAllByRole('row')[1]).getAllByRole('cell');
  expect(within(cells[1]).getByRole('link', { name: edition.title })).toHaveAttribute(
    'href',
    `/boards/${edition.board_id}`
  );
  expect(cells[2]).toHaveTextContent('Developer');
  expect(cells[3].querySelector('time')).toHaveAttribute('datetime', edition.published_at);
  expect(cells[4]).toHaveTextContent('Sources newer');
  const user = userEvent.setup();
  await user.tab();
  expect(link).toHaveFocus();
  await user.tab();
  expect(within(cells[1]).getByRole('link', { name: edition.title })).toHaveFocus();
  await user.tab();
  expect(screen.getByRole('button', { name: 'Load more reports' })).toHaveFocus();
  await user.keyboard('{Enter}');
  await waitFor(() => expect(screen.getAllByRole('row')).toHaveLength(3));
  expect(api.lastRequest('get', REPORTS).query.get('cursor')).toBe('cursor-page-2');
  expect(screen.queryByRole('button', { name: 'Load more reports' })).not.toBeInTheDocument();
});
