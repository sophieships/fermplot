import type { QueryClient } from '@tanstack/react-query';
import { act, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { expect, onTestFinished, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredBody,
  type RecordedRequest,
  type TypedResponse,
  typedResponse,
} from '@/__tests__/fetch-stub';
import { sessionCapabilities, writableArtifacts } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { SessionOperation } from '@/lib/validation/capabilities.schema';
import { ids } from './study-results-fixtures';

/** Serves the test user's workspace every planning and response operation that `can` admits. */
export function serveCapabilities(
  api: ApiFetchStub,
  can: (operation: SessionOperation) => boolean = () => true
) {
  const admits = (operation: string) => can(operation as SessionOperation);
  const { planning, responses } = sessionCapabilities({ workspaceId: 'w' }).capabilities;
  api.on('get', '/api/capabilities', () =>
    sessionCapabilities({
      workspaceId: 'w',
      capabilities: {
        artifacts: writableArtifacts,
        planning: {
          ...planning,
          operations: [...planning.operations, 'experiments.archive', 'experiments.restore'].filter(
            admits
          ),
        },
        responses: { ...responses, operations: responses.operations.filter(admits) },
      },
    })
  );
}

/** Waits out the first reads: a section remounts, and drops what a test did, once they settle. */
export async function settle(client: QueryClient) {
  await waitFor(() => expect(client.isFetching()).toBe(0));
}

export const studyEtag = (revision = '1', id: string = ids.experiment) =>
  `"experiment:${id}:${revision}"`;

/** A study document under the entity tag of its record revision. */
export function versioned<T>(body: T, revision?: string, id?: string) {
  return typedResponse(body, { headers: { ETag: studyEtag(revision, id) } });
}

/** The connection drops, so the client cannot tell whether the server applied the request. */
export const connectionLost = () => Promise.reject(new TypeError('Failed to fetch'));

/** Renders `ui` for a scientist, once its capabilities and first reads have arrived. */
export async function renderStudy(
  ui: ReactElement,
  options: Parameters<typeof renderWithProviders>[1] = {}
) {
  const view = await renderWithProviders(ui, { auth: { role: 'scientist' }, ...options });
  await settle(view.queryClient);
  return view;
}

/**
 * Splits `reply` so that its headers arrive at once and its body only on `deliver`. Aborting the
 * request then cannot stop it, and the page has to discard the late success itself.
 */
export function lateBody<T>({ value, init }: TypedResponse<T>) {
  const { response, resolve } = deferredBody<T>();
  new Headers(init.headers).forEach((header, name) => response.headers.set(name, header));
  const deliver = () =>
    act(async () => {
      resolve(value);
      // The body is read over several tasks.
      await new Promise((done) => setTimeout(done));
    });
  return { response, deliver };
}

/** Has the open page read its capabilities again, as a refocus does. */
export async function refreshCapabilities(client: QueryClient) {
  await act(async () => {
    await client.invalidateQueries({ queryKey: ['session-capabilities'] });
    // The query client notifies the page on a timer of its own.
    await new Promise((resolve) => setTimeout(resolve));
  });
}

/** What the server deduplicates and guards a command by. A replay repeats all of it. */
export function command({ path, body, headers }: RecordedRequest) {
  return { path, body, key: headers.get('Idempotency-Key'), revision: headers.get('If-Match') };
}

/** Records each file the page saves, in place of the browser's download. */
export function recordDownloads() {
  const blobs: Blob[] = [];
  const names: string[] = [];
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
    blobs.push(blob as Blob);
    return 'blob:download';
  });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    names.push(this.download);
  });
  onTestFinished(() => void vi.restoreAllMocks());
  return { blobs, names };
}

export function plannedUnit(overrides: Partial<PlannedUnit> = {}): PlannedUnit {
  return {
    id: ids.experiment,
    current_run_id: null,
    label: 'Feed slot',
    position: 1,
    sample_role: 'unclassified',
    design_role: 'unspecified',
    replicate_kind: 'unspecified',
    block_label: null,
    replicate_group: null,
    placement: null,
    note: null,
    retired_at: null,
    ...overrides,
  };
}
