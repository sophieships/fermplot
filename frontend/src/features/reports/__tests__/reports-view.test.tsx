import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import ReportsView from '../reports-view';
import { reportDetail } from './report-test-fixtures';

vi.mock(
  '@/lib/api/endpoints/reports',
  () =>
    ({ reportsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/reports')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace', isSwitching: false }),
}));
beforeEach(() => {
  vi.clearAllMocks();
});

it('shows an honest empty state and a keyboard-reachable board link', async () => {
  vi.mocked(reportsAPI.list).mockResolvedValue({ schema_version: 1, items: [], next_cursor: null });
  await renderWithProviders(<ReportsView />);
  expect(
    await screen.findByText('No report has been published in this workspace yet.')
  ).toBeInTheDocument();
  await userEvent.setup().tab();
  expect(screen.getByRole('link', { name: 'Open boards' })).toHaveFocus();
});
it('pages by the returned cursor, with board, publisher, time and source status in separate columns', async () => {
  const edition = reportDetail({ source_state: 'newer', reasons: ['run_changed'] }).publication;
  const next = { ...edition, id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', edition_number: 2 };
  vi.mocked(reportsAPI.list)
    .mockResolvedValueOnce({
      schema_version: 1,
      items: [edition],
      next_cursor: 'cursor-page-2',
    })
    .mockResolvedValueOnce({ schema_version: 1, items: [next], next_cursor: null });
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
  expect(reportsAPI.list).toHaveBeenLastCalledWith(
    { cursor: 'cursor-page-2' },
    { signal: expect.any(AbortSignal) }
  );
  expect(screen.queryByRole('button', { name: 'Load more reports' })).not.toBeInTheDocument();
});

it('shows neutral labels for unfamiliar source, definition and evidence statuses', async () => {
  const edition = reportDetail().publication;
  Reflect.set(edition.source_status, 'source_state', '__proto__');
  Reflect.set(edition.source_status, 'definition_state', 'constructor');
  Reflect.set(edition.source_status, 'evidence_state', '__proto__');
  Reflect.set(edition.source_status, 'reasons', ['constructor']);
  vi.mocked(reportsAPI.list).mockResolvedValue({
    schema_version: 1,
    items: [edition],
    next_cursor: null,
  });
  await renderWithProviders(<ReportsView />);
  expect(await screen.findByText('Source status unknown')).toBeInTheDocument();
  expect(
    screen.getByText('Definition status unknown · Evidence status unknown')
  ).toBeInTheDocument();
  expect(screen.getByText('Constructor')).toBeInTheDocument();
});
