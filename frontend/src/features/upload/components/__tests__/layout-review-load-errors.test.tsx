import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { stagedReceipt } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { answerProfileCommands } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import { LayoutReview } from '../layout-review';
import { chooseDayFirst, readings, STAGED, semicolon } from './layout-review-fixtures';

const api = vi.hoisted(() => ({
  stage: vi.fn(),
  inspect: vi.fn(),
  preview: vi.fn(),
  series: vi.fn(),
}));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
const profiles = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  propose: vi.fn(),
  approve: vi.fn(),
  revision: vi.fn(),
}));
vi.mock('@/lib/api/endpoints/source-profiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/endpoints/source-profiles')>()),
  sourceProfilesAPI: profiles,
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

function openReview() {
  api.inspect.mockResolvedValue(semicolon);
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LayoutReview
        file={new File(['Timestamp;pH'], 'export.csv')}
        timezone="UTC"
        busy={false}
        blockedReason={null}
        onUpload={vi.fn()}
      />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue(stagedReceipt(STAGED));
  api.preview.mockResolvedValue(readings);
  answerProfileCommands(profiles);
});

it('shows why the inspection failed and reads the file again on retry', async () => {
  openReview();
  api.inspect.mockRejectedValueOnce(new Error('Inspection unavailable'));

  expect(await screen.findByText('Inspection unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('heading', { name: 'Review the layout' })).toBeVisible();
});

it('shows why the preview failed and reads it again on retry', async () => {
  api.preview.mockRejectedValueOnce(new Error('Preview unavailable'));
  openReview();
  await chooseDayFirst();

  const alert = await screen.findByRole('alert');
  expect(within(alert).getByText('Preview unavailable')).toBeVisible();
  fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled());
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
