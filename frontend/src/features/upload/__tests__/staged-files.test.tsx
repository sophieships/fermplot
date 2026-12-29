import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { sessionStore } from '@/__tests__/session-storage';
import {
  seriesListing,
  splitOutcome,
  splitReceipt,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type {
  SourceFileSplit,
  SourceFileSplitReceipt,
  StagedSourceFileReceipt,
} from '@/lib/api/endpoints/source-files';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { StageFiles } from '../components/stage-files';
import { useLayoutSplit } from '../hooks/use-layout-split';
import { useStageFiles } from '../hooks/use-stage-files';
import {
  dropConnection,
  READ_SPLIT,
  replayKey,
  SERIES,
  SPLIT,
  STAGE,
  settle,
  stagedNames,
  stubUploadApi,
} from './upload-api';

const TIMESERIES: LayoutFields = { target: 'timeseries' };

let api: ApiFetchStub;
const stageKeys = () => api.requestsTo('post', STAGE).map(replayKey);

function Staging({ files }: { files: readonly File[] }) {
  return <StageFiles files={files} staging={useStageFiles()} />;
}

const csv = (name: string) => new File(['t,v\n0,1\n'], name, { type: 'text/csv' });

/** The client sends a busy server the same command four times, backing off for up to a minute. */
async function waitForRetries() {
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  await settle();
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  sessionStore();
  api = stubUploadApi();
  api.on('post', SERIES, seriesListing(['R1', 'R2']));
  api.on('post', SPLIT, splitReceipt);
  api.on('get', READ_SPLIT, splitOutcome(['R1', 'R2'], {}));
});

afterEach(() => {
  vi.useRealTimers();
});

it('stages each file as its own command and resends only the ones not staged', async () => {
  const selected = [csv('a.csv'), csv('b.csv'), csv('c.csv')];
  let failing = true;
  api.on('post', STAGE, ({ body }) => {
    const { name } = (body as FormData).get('file') as File;
    if (failing && name === 'b.csv') return refusal(503, 'Service Unavailable');
    if (failing && name === 'c.csv') return refusal(413, { code: 'upload_too_large' });
    return stagedReceipt();
  });
  render(<Staging files={selected} />);

  fireEvent.click(screen.getByRole('button', { name: 'Stage 3 files' }));

  await waitForRetries();
  expect(stagedNames(api)).toEqual(['a.csv', 'b.csv', 'b.csv', 'b.csv', 'b.csv', 'c.csv']);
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
  const [, ...bKeys] = stageKeys();
  const cKey = bKeys.pop();
  expect(new Set(bKeys).size).toBe(1);
  expect(new Set(stageKeys()).size).toBe(3);

  failing = false;
  fireEvent.click(screen.getByRole('button', { name: 'Stage 3 files' }));

  await waitFor(() => expect(stagedNames(api).slice(6)).toEqual(['b.csv', 'c.csv']));
  expect(stageKeys()[6]).toBe(bKeys[0]);
  expect(stageKeys()[7]).not.toBe(cKey);
  expect(await screen.findByRole('status')).toHaveTextContent('3 of 3 staged');
  expect(screen.queryByRole('list', { name: 'Not staged' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Stage 3 files' })).toBeDisabled();
});

it("keeps a file's key when the server rate-limits it", async () => {
  api.on('post', STAGE, ({ body }) =>
    ((body as FormData).get('file') as File).name === 'a.csv'
      ? refusal(429, 'Too Many Requests')
      : stagedReceipt()
  );
  render(<Staging files={[csv('a.csv'), csv('b.csv')]} />);

  fireEvent.click(screen.getByRole('button', { name: 'Stage 2 files' }));
  await waitForRetries();
  expect(stagedNames(api)).toEqual(['a.csv', 'a.csv', 'a.csv', 'a.csv', 'b.csv']);
  api.on('post', STAGE, stagedReceipt());
  fireEvent.click(await screen.findByRole('button', { name: 'Stage 2 files' }));

  await waitFor(() => expect(stagedNames(api).slice(5)).toEqual(['a.csv']));
  expect(stageKeys()[5]).toBe(stageKeys()[0]);
});

it('sends no further file once the page that staged them is gone', async () => {
  const landing = deferredReply<StagedSourceFileReceipt>();
  api.on('post', STAGE, landing.promise);
  const view = render(<Staging files={[csv('a.csv'), csv('b.csv')]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Stage 2 files' }));
  await waitFor(() => expect(stagedNames(api)).toHaveLength(1));

  view.unmount();
  landing.resolve(stagedReceipt());
  await settle();

  expect(stagedNames(api)).toEqual(['a.csv']);
});

function renderSplit(profile = TIMESERIES) {
  return renderHook(() => useLayoutSplit('staged', profile, 'UTC'), {
    wrapper: testQueryWrapper(),
  });
}

async function loseSplit() {
  api.on('post', SPLIT, inTurn<SourceFileSplitReceipt>(dropConnection, splitReceipt));
  const first = renderSplit();
  await waitFor(() => expect(first.result.current.rows).toHaveLength(2));
  act(() => first.result.current.placeEmpty((label) => `plate ${label}`));
  await act(() => first.result.current.submit());
  expect(first.result.current.error).toMatch(/could not be confirmed/);
  first.unmount();
}

it('sends a lost split once more under its key on the next mount and follows its outcome', async () => {
  await loseSplit();

  const second = renderSplit();
  await waitFor(() =>
    expect(
      second.result.current.outcome.data?.series.map(({ series, status }) => [series, status])
    ).toEqual([
      ['R1', 'completed'],
      ['R2', 'completed'],
    ])
  );
  expect(api.requestsTo('post', SPLIT)).toHaveLength(2);
  const [lost, replayed] = api.requestsTo('post', SPLIT);
  expect(replayed.pathParams).toEqual(lost.pathParams);
  expect(replayed.body).toEqual(lost.body);
  expect(replayKey(replayed)).toBe(replayKey(lost));
});

it('holds a lost split back while the layout differs from the one it was sent under', async () => {
  await loseSplit();

  const other = renderSplit({ target: 'timeseries', series: null });
  await waitFor(() => expect(other.result.current.rows).toHaveLength(2));
  expect(api.requestsTo('post', SPLIT)).toHaveLength(1);
  other.unmount();

  renderSplit();
  await waitFor(() => expect(api.requestsTo('post', SPLIT)).toHaveLength(2));
});

it('reads the split again until no series is still ingesting', async () => {
  const ended = splitOutcome(['R1', 'R2'], { R2: 'layout_cell_invalid' });
  const running: SourceFileSplit = {
    ...ended,
    active: 1,
    series: ended.series.map((one) => ({ ...one, status: 'running' as const, failure: null })),
    failures: [],
  };
  api.on('get', READ_SPLIT, inTurn(running, ended));
  const { result } = renderSplit();
  await waitFor(() => expect(result.current.rows).toHaveLength(2));
  act(() => result.current.placeEmpty((label) => `plate ${label}`));

  vi.useFakeTimers();
  act(() => void result.current.submit());
  await settle();
  await settle();
  expect(result.current.outcome.data?.active).toBe(1);
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  await settle();
  expect(result.current.outcome.data?.failures).toEqual(ended.failures);
  expect(api.requestsTo('get', READ_SPLIT)).toHaveLength(2);
});
