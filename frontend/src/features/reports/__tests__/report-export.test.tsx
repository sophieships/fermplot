import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { reportExportsAPI } from '@/lib/api/endpoints/reports';
import { APIError, NetworkError } from '@/lib/api/errors';
import { ReportExport } from '../components/report-export';
import {
  exportPage,
  exportRead,
  exportReceipt,
  EXPORT_ID,
  versionedReport,
} from './report-test-fixtures';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/reports', () => ({
  reportExportsAPI: { create: vi.fn(), list: vi.fn(), get: vi.fn(), content: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/reports')>);
const auth = vi.hoisted(() => ({ role: 'technician', principalType: 'user', delegated: false }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    isSwitching: false,
    principal: { principal_type: auth.principalType, active_workspace: { role: auth.role } },
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: () => true,
    isLoading: false,
    error: null,
    data: { delegated: auth.delegated ? {} : null },
  }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  auth.role = 'technician';
  auth.principalType = 'user';
  auth.delegated = false;
  vi.mocked(reportExportsAPI.create).mockResolvedValue(exportReceipt());
  vi.mocked(reportExportsAPI.list).mockResolvedValue(exportPage([]));
});
afterEach(() => vi.useRealTimers());

async function renderExport() {
  const report = versionedReport();
  const view = renderWithProviders(
    <ReportExport publicationId={report.data.publication.id} etag={report.etag} />
  );
  await act(async () => {});
  return { ...report, unmount: view.unmount };
}

it('resumes the open export after a remount instead of offering a second request', async () => {
  vi.mocked(reportExportsAPI.get).mockResolvedValue(exportRead('running'));
  const report = await renderExport();
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Request export' }));
  expect(await screen.findByText('Export running.')).toBeInTheDocument();
  report.unmount();

  vi.mocked(reportExportsAPI.list).mockResolvedValue(exportPage([exportRead('running')]));
  await renderExport();
  expect(await screen.findByText('Export running.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Request export' })).toBeDisabled();
  expect(reportExportsAPI.create).toHaveBeenCalledTimes(1);
  expect(reportExportsAPI.list).toHaveBeenLastCalledWith(
    report.data.publication.id,
    { state: ['queued', 'running'], limit: 1 },
    { signal: expect.any(AbortSignal) }
  );
});
it('enqueues, polls until the stored file exists, and downloads through the authorized client', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  vi.mocked(reportExportsAPI.get)
    .mockResolvedValueOnce(exportRead('queued'))
    .mockResolvedValueOnce(exportRead('running'))
    .mockResolvedValue(exportRead('succeeded'));
  vi.mocked(reportExportsAPI.content).mockResolvedValue({
    blob: new Blob(['%PDF-test']),
    filename: 'Titer-study-edition-1-abcdef01.pdf',
  });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
  const report = await renderExport();
  const user = userEvent.setup();
  expect(reportExportsAPI.get).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Request export' }));
  expect(await screen.findByText('Export queued.')).toBeInTheDocument();
  expect(screen.getByText('Export requested.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Download PDF' })).not.toBeInTheDocument();
  expect(reportExportsAPI.create).toHaveBeenCalledWith(
    report.data.publication.id,
    { format: 'pdf', renderer_profile: 'publication-v1' },
    expect.stringMatching(/^ui-/),
    report.etag
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1999);
  });
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(1);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1);
  });
  expect(await screen.findByText('Export running.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Download PDF' })).not.toBeInTheDocument();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000);
  });
  const download = await screen.findByRole('button', { name: 'Download PDF' });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(60000);
  });
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(3);
  expect(reportExportsAPI.get).toHaveBeenLastCalledWith(EXPORT_ID, {
    signal: expect.any(AbortSignal),
  });
  await user.click(download);
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  expect(reportExportsAPI.content).toHaveBeenCalledWith(EXPORT_ID);
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('mock-object-url');
  click.mockRestore();
});
it('explains export_unavailable instead of claiming an unconfirmed enqueue', async () => {
  vi.mocked(reportExportsAPI.create).mockRejectedValue(
    new APIError(503, 'Unavailable', {
      detail: { code: 'export_unavailable', renderer_profile: 'publication-v1' },
    })
  );
  await renderExport();
  await userEvent.setup().click(screen.getByRole('button', { name: 'Request export' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('no healthy compatible export worker');
  expect(reportExportsAPI.get).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Download PDF' })).not.toBeInTheDocument();
});
it('stops on failed status and offers a fresh request without a download', async () => {
  vi.mocked(reportExportsAPI.get).mockResolvedValue(exportRead('failed'));
  await renderExport();
  await userEvent.setup().click(screen.getByRole('button', { name: 'Request export' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Export failed.'));
  expect(screen.getByRole('button', { name: 'Request export' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Download PDF' })).not.toBeInTheDocument();
});

async function requestAndPoll(ms = 60000) {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  await renderExport();
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  await user.click(screen.getByRole('button', { name: 'Request export' }));
  await waitFor(() => expect(reportExportsAPI.get).toHaveBeenCalled());
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function failReads(mock: ReturnType<typeof vi.mocked<typeof reportExportsAPI.get>>, count: number) {
  for (let i = 0; i < count; i += 1) mock.mockRejectedValueOnce(new APIError(503, 'Unavailable', {}));
  return mock;
}

it('keeps polling through transient status errors until the export ends', async () => {
  vi.mocked(reportExportsAPI.get)
    .mockRejectedValueOnce(new NetworkError('connection lost'))
    .mockRejectedValueOnce(new APIError(503, 'Unavailable', {}))
    .mockResolvedValue(exportRead('succeeded'));
  await requestAndPoll();
  expect(screen.getByRole('button', { name: 'Download PDF' })).toBeInTheDocument();
  expect(screen.queryByText('Export status could not be read.')).not.toBeInTheDocument();
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(3);
});

it('stops polling on a client error and lets a new export be requested', async () => {
  vi.mocked(reportExportsAPI.get).mockRejectedValue(new APIError(404, 'Not Found', {}));
  await requestAndPoll();
  expect(screen.getByText('Export status could not be read.')).toBeInTheDocument();
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Request export' })).toBeEnabled();
});

it('keeps the request locked when every status read fails and retries the read', async () => {
  vi.mocked(reportExportsAPI.get).mockRejectedValue(new APIError(503, 'Unavailable', {}));
  await requestAndPoll();
  await advance(200000);
  expect(screen.getByText('Export status could not be read.')).toBeInTheDocument();
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(10);
  expect(screen.getByRole('button', { name: 'Request export' })).toBeDisabled();

  vi.mocked(reportExportsAPI.get).mockResolvedValue(exportRead('failed'));
  await userEvent
    .setup({ advanceTimers: vi.advanceTimersByTime })
    .click(screen.getByRole('button', { name: 'Retry status' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Export failed.'));
  expect(screen.getByRole('button', { name: 'Request export' })).toBeEnabled();
  expect(reportExportsAPI.create).toHaveBeenCalledTimes(1);
});

it('keeps the request locked when the open export lookup fails until a retry finds none', async () => {
  vi.mocked(reportExportsAPI.list).mockRejectedValueOnce(new APIError(503, 'Unavailable', {}));
  await renderExport();
  await screen.findByText('Open exports could not be read.');
  expect(screen.getByRole('button', { name: 'Request export' })).toBeDisabled();

  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Request export' })).toBeEnabled()
  );
  expect(screen.queryByText('Open exports could not be read.')).not.toBeInTheDocument();
  expect(reportExportsAPI.list).toHaveBeenCalledTimes(2);
});

it('gives up after ten failed reads in a row, keeps the last state and the request locked, and retries on request', async () => {
  vi.mocked(reportExportsAPI.get)
    .mockResolvedValueOnce(exportRead('running'))
    .mockRejectedValue(new APIError(503, 'Unavailable', {}));
  await requestAndPoll();
  expect(screen.queryByText('Export status could not be read.')).not.toBeInTheDocument();
  await advance(200000);
  expect(screen.getByText('Export status could not be read.')).toBeInTheDocument();
  expect(screen.getByText('Export running.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Request export' })).toBeDisabled();
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(11);
  await advance(600000);
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(11);

  vi.mocked(reportExportsAPI.get)
    .mockResolvedValueOnce(exportRead('running'))
    .mockResolvedValue(exportRead('succeeded'));
  await userEvent
    .setup({ advanceTimers: vi.advanceTimersByTime })
    .click(screen.getByRole('button', { name: 'Retry status' }));
  expect(await screen.findByText('Export running.')).toBeInTheDocument();
  expect(screen.queryByText('Export status could not be read.')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Request export' })).toBeDisabled();
  await advance(2000);
  expect(await screen.findByRole('button', { name: 'Download PDF' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Request export' })).toBeEnabled();
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(13);
});

it('counts only consecutive failed reads toward the bound', async () => {
  const get = vi.mocked(reportExportsAPI.get).mockResolvedValueOnce(exportRead('running'));
  failReads(get, 9).mockResolvedValueOnce(exportRead('running'));
  failReads(get, 9).mockResolvedValue(exportRead('succeeded'));
  await requestAndPoll(600000);
  expect(screen.getByRole('button', { name: 'Download PDF' })).toBeInTheDocument();
  expect(screen.queryByText('Export status could not be read.')).not.toBeInTheDocument();
  expect(reportExportsAPI.get).toHaveBeenCalledTimes(21);
});

it.each([
  ['viewer', 'user', false],
  ['technician', 'service', false],
  ['scientist', 'user', true],
])('prevents export requests for %s %s delegated=%s', async (role, principalType, delegated) => {
  Object.assign(auth, { role, principalType, delegated });
  await renderExport();
  const request = screen.getByRole('button', { name: 'Request export' });
  expect(request).toBeDisabled();
  expect(screen.getByText(/technician, scientist, or admin session/)).toBeInTheDocument();
  await userEvent.setup().click(request);
  expect(reportExportsAPI.create).not.toHaveBeenCalled();
});
