import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import { BoardTextCell } from '../components/board-text-cell';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { get: vi.fn(), create: vi.fn(), request: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

const create = vi.mocked(artifactsAPI.create);

function sentKeys(): string[] {
  return create.mock.calls.map((call) => call[2]);
}

async function write(text: string) {
  await renderWithProviders(
    <BoardTextCell
      items={[]}
      held={false}
      onComposed={vi.fn()}
      onDiscard={vi.fn()}
      onSaving={vi.fn()}
    />
  );
  await userEvent.type(screen.getByRole('textbox', { name: 'Text' }), text);
}

async function add() {
  await userEvent.click(screen.getByRole('button', { name: 'Add to board' }));
  await screen.findByRole('button', { name: 'Add to board' });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('a text save whose answer was lost', () => {
  it.each([
    ['a server error', new APIError(503, 'Unavailable')],
    ['a network error', new TypeError('Failed to fetch')],
  ])('after %s shows the failure and retries with the same key', async (_name, failure) => {
    create.mockRejectedValue(failure);
    await write('Treated ran higher.');

    await add();
    expect(await screen.findByText(/could not be confirmed/)).toBeInTheDocument();
    await add();

    expect(sentKeys()).toHaveLength(2);
    expect(sentKeys()[1]).toBe(sentKeys()[0]);
  });

  it('sends changed text under a new key', async () => {
    create.mockRejectedValue(new APIError(503, 'Unavailable'));
    await write('Treated ran higher.');

    await add();
    await userEvent.type(screen.getByRole('textbox', { name: 'Text' }), ' Again.');
    await add();

    expect(sentKeys()).toHaveLength(2);
    expect(sentKeys()[1]).not.toBe(sentKeys()[0]);
  });
});
