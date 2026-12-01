import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  boardDetail,
  boardIds,
  chartItem,
  chartMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { reportsAPI } from '@/lib/api/endpoints/reports';
import { PublicationDialog } from '../components/publication-dialog';
import { usePublicationReview } from '../hooks/use-publication-review';

vi.mock('../hooks/use-publication-review', () => ({ usePublicationReview: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/reports',
  () =>
    ({ reportsAPI: { publish: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/reports')
    >
);
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ enabled: () => true, can: () => true, isLoading: false }),
}));

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div>Chart</div>,
}));

it.each([
  ['data_state', '__proto__'],
  ['data_state', 'recomputing'],
  ['reasons', '__proto__'],
  ['reasons', 'recomputing'],
])('blocks publishing when freshness %s contains %s', async (field, value) => {
  const chart = chartMaterialization();
  Reflect.set(chart.freshness, field, field === 'reasons' ? [value] : value);
  const board = versionedBoard(boardDetail([chartItem()]));
  vi.mocked(usePublicationReview, { partial: true }).mockReturnValue({
    data: { ...board, materials: [chart], narrativeVersions: [null] },
    isPending: false,
    isFetching: false,
  });

  const user = userEvent.setup();
  await renderWithProviders(
    <PublicationDialog boardId={boardIds.board} title="Strain review" disabled={false} />
  );
  await user.click(screen.getByRole('button', { name: 'Publish' }));

  const dialog = within(screen.getByRole('dialog'));
  expect(
    within(dialog.getByRole('listitem', { name: 'Synthetic titer' })).getByText('Freshness unknown')
  ).toBeInTheDocument();
  expect(dialog.queryByRole('checkbox', { name: /I have reviewed/ })).toBeNull();
  const publish = dialog.getByRole('button', { name: 'Publish' });
  expect(publish).toBeDisabled();
  await user.click(publish);
  expect(reportsAPI.publish).not.toHaveBeenCalled();
});
