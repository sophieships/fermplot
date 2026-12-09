import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { chartItem } from '@/__tests__/fixtures/board-test-fixtures';
import '@/__tests__/select-option';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import { BoardTextCell } from '../components/board-text-cell';
import { draftItem } from '../lib/board-document';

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

it('returns keyboard focus to the picker on Escape and to the caret after insertion', async () => {
  await renderWithProviders(
    <BoardTextCell
      items={[draftItem(chartItem())]}
      held={false}
      onComposed={vi.fn()}
      onDiscard={vi.fn()}
      onSaving={vi.fn()}
    />
  );
  const user = userEvent.setup();
  const text = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Text' });
  const picker = screen.getByRole('combobox', { name: 'Insert citation' });
  await user.type(text, 'Ran higher.');
  await user.keyboard('{ArrowLeft}');
  await user.tab();
  expect(document.activeElement).toBe(picker);

  await user.keyboard('{Enter}');
  await screen.findByRole('option', { name: '1 · Synthetic titer' });
  await user.keyboard('{Escape}');

  await waitFor(() => expect(document.activeElement).toBe(picker));
  expect(text).toHaveValue('Ran higher.');

  await user.keyboard('{Enter}');
  const option = await screen.findByRole('option', { name: '1 · Synthetic titer' });
  await waitFor(() => expect(document.activeElement).toBe(option));
  await user.keyboard('{Enter}');

  await waitFor(() => expect(document.activeElement).toBe(text));
  expect(text).toHaveValue('Ran higher[](cite:1).');
  expect([text.selectionStart, text.selectionEnd]).toEqual([20, 20]);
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
