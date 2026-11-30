import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { APIError } from '@/lib/api/errors';
import { StageFiles } from '../components/stage-files';
import { useStageFiles } from '../hooks/use-stage-files';

const files = vi.hoisted(() => ({ stage: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: files }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);

const RECEIPT = {
  receipt_id: '11111111-1111-4111-8111-111111111111',
  operation: 'source_files.stage',
  idempotency_key: 'k',
  status_code: 201,
  committed_at: '2026-11-14T09:00:00Z',
  result: { kind: 'staged_source_file', id: '22222222-2222-4222-8222-222222222222' },
};

function Staging({ files: selected }: { files: readonly File[] }) {
  return <StageFiles files={selected} staging={useStageFiles()} />;
}

const csv = (name: string) => new File(['t,v\n0,1\n'], name, { type: 'text/csv' });

beforeEach(() => vi.clearAllMocks());

it('stages each file as its own command and resends only the ones not staged', async () => {
  const selected = [csv('a.csv'), csv('b.csv'), csv('c.csv')];
  files.stage
    .mockResolvedValueOnce(RECEIPT)
    .mockRejectedValueOnce(new APIError(503, 'Service Unavailable'))
    .mockRejectedValueOnce(
      new APIError(413, 'Content Too Large', { detail: { code: 'upload_too_large' } })
    );
  render(<Staging files={selected} />);

  fireEvent.click(screen.getByRole('button', { name: 'Stage 3 files' }));

  await waitFor(() => expect(files.stage).toHaveBeenCalledTimes(3));
  expect(await screen.findByRole('status')).toHaveTextContent('1 of 3 staged');
  const failed = screen.getByRole('list', { name: 'Not staged' });
  expect(
    within(failed)
      .getAllByRole('listitem')
      .map((item) => item.textContent)
  ).toEqual([
    'b.csv: The result could not be confirmed. Stage again to recover it.',
    'c.csv: This file exceeds the upload size limit.',
  ]);
  const keys = files.stage.mock.calls.map((call) => call[1]);
  expect(new Set(keys).size).toBe(3);

  files.stage.mockResolvedValue(RECEIPT);
  fireEvent.click(screen.getByRole('button', { name: 'Stage 3 files' }));

  await waitFor(() => expect(files.stage).toHaveBeenCalledTimes(5));
  expect(files.stage.mock.calls[3][0]).toBe(selected[1]);
  expect(files.stage.mock.calls[3][1]).toBe(keys[1]);
  expect(files.stage.mock.calls[4][0]).toBe(selected[2]);
  expect(files.stage.mock.calls[4][1]).not.toBe(keys[2]);
  expect(await screen.findByRole('status')).toHaveTextContent('3 of 3 staged');
  expect(screen.queryByRole('list', { name: 'Not staged' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Stage 3 files' })).toBeDisabled();
});

it("keeps a file's key when the server rate-limits it", async () => {
  const selected = [csv('a.csv'), csv('b.csv')];
  files.stage
    .mockRejectedValueOnce(new APIError(429, 'Too Many Requests', {}))
    .mockResolvedValue(RECEIPT);
  render(<Staging files={selected} />);

  fireEvent.click(screen.getByRole('button', { name: 'Stage 2 files' }));
  await waitFor(() => expect(files.stage).toHaveBeenCalledTimes(2));
  fireEvent.click(await screen.findByRole('button', { name: 'Stage 2 files' }));

  await waitFor(() => expect(files.stage).toHaveBeenCalledTimes(3));
  expect(files.stage.mock.calls[2][0]).toBe(selected[0]);
  expect(files.stage.mock.calls[2][1]).toBe(files.stage.mock.calls[0][1]);
});

it('sends no further file once the page that staged them is gone', async () => {
  let land: (receipt: typeof RECEIPT) => void = () => {};
  files.stage.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        land = resolve;
      })
  );
  const view = render(<Staging files={[csv('a.csv'), csv('b.csv')]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Stage 2 files' }));
  await waitFor(() => expect(files.stage).toHaveBeenCalledTimes(1));

  view.unmount();
  land(RECEIPT);
  await new Promise((resolve) => setTimeout(resolve, 0));

  expect(files.stage).toHaveBeenCalledTimes(1);
});
