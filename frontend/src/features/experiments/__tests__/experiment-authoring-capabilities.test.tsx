import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { TestAuthProvider } from '@/__tests__/test-app';
import { ValidationError } from '@/lib/api/errors';
import { ExperimentAuthoring } from '../components/experiment-authoring';

const workspaceId = 'ffffffff-1111-4222-8333-444444444444';

const signedInAs = () => ({ workspaceId, role: 'scientist' });

afterEach(() => vi.unstubAllGlobals());

it('keeps New experiment unavailable for an unsupported capabilities version', async () => {
  const projection = sessionCapabilities({
    workspaceId,
    capabilities: { planning: { enabled: true, operations: ['experiments.create'] } },
  });
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockResolvedValueOnce(jsonResponse({ ...projection, schema_version: 2 }))
  );
  const client = createTestQueryClient();
  render(
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>
        <ExperimentAuthoring />
      </TestAuthProvider>
    </QueryClientProvider>
  );

  await waitFor(() => {
    const [query] = client.getQueryCache().findAll({ queryKey: ['session-capabilities'] });
    expect(query?.state.error).toBeInstanceOf(ValidationError);
  });
  expect(screen.queryByRole('button', { name: 'New experiment' })).not.toBeInTheDocument();
});
