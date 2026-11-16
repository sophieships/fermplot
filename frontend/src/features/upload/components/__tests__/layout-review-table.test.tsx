import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  headerRowOutOfRange,
  offlineTableInspection,
  workbookInspection,
} from '@/lib/validation/__tests__/source-file-fixtures';
import type { TableChoice } from '@/lib/api/endpoints/source-files';
import { APIError } from '@/lib/api/errors';
import { LayoutReview } from '../layout-review';

const api = vi.hoisted(() => ({ stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

const STAGED = workbookInspection.id;
const readings = { schema_version: 1, series: [], accounting: null, refusal: null };
const onApprove = vi.fn();

function inspected(choice: TableChoice) {
  if (choice.headerRow === 99) {
    return Promise.reject(new APIError(422, 'Unprocessable Content', headerRowOutOfRange));
  }
  return Promise.resolve(choice.headerRow === 1 ? offlineTableInspection : workbookInspection);
}

function openReview() {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LayoutReview
        file={new File(['PK'], 'Run 7.xlsx')}
        timezone="UTC"
        busy={false}
        blockedReason={null}
        onApprove={onApprove}
      />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
}

function setHeaderRow(row: string) {
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Header row' }), {
    target: { value: row },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  api.stage.mockResolvedValue({ result: { kind: 'staged_source_file', id: STAGED } });
  api.inspect.mockImplementation((_id: string, choice: TableChoice) => inspected(choice));
  api.preview.mockResolvedValue(readings);
});

it('names the bound of a header row past the sheet and keeps the table it had', async () => {
  openReview();
  expect(await screen.findByRole('spinbutton', { name: 'Header row' })).toHaveValue(8);

  setHeaderRow('99');

  const alert = await screen.findByRole('alert');
  const message = "Row 99 of sheet 'Vessel 1' is blank or past its last row, 48";
  for (const text of ['Header row out of range', message, '99', '48']) {
    expect(within(alert).getByText(text)).toBeVisible();
  }
  expect(screen.getByRole('cell', { name: 'Temp (°C)' })).toBeVisible();
  expect(api.inspect).toHaveBeenLastCalledWith(
    STAGED,
    { sheet: 'Vessel 1', headerRow: 99 },
    expect.anything()
  );
});

it('drafts from a header row set by hand and approves what it reads', async () => {
  openReview();
  await screen.findByRole('spinbutton', { name: 'Header row' });

  setHeaderRow('1');

  expect(await screen.findByRole('cell', { name: 'OD600' })).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Header row' })).toHaveValue(1);
  const approve = screen.getByRole('button', { name: 'Approve' });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);

  const [, profile] = onApprove.mock.calls[0];
  expect(profile.container).toEqual({ kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 });
  expect(profile.header).toEqual({ find: ['Time (h)', 'OD600'] });
});
