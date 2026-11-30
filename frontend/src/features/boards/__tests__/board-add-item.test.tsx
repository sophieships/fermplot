import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactRead, page } from '@/features/artifacts/__tests__/artifact-test-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { BoardAddItem } from '../components/board-add-item';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({ artifactsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/artifacts')
    >
);
vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

async function openPicker(artifact: ReturnType<typeof artifactRead>) {
  vi.mocked(artifactsAPI.list).mockResolvedValue(page([artifact]));
  const onPlace = vi.fn();
  const user = userEvent.setup();
  renderWithProviders(<BoardAddItem items={[]} disabled={false} onPlace={onPlace} />);
  await user.click(screen.getByRole('button', { name: 'Add artifact' }));
  const add = await screen.findByRole('button', { name: 'Add' });
  return { add, onPlace, user };
}

it('shows an unfamiliar artifact kind and makes Add unavailable', async () => {
  const artifact = artifactRead();
  Reflect.set(artifact, 'kind', '__proto__');

  const { add, onPlace, user } = await openPicker(artifact);

  expect(screen.getByText(/^Unknown artifact kind/)).toBeInTheDocument();
  expect(add).toBeDisabled();
  await user.click(add);
  expect(onPlace).not.toHaveBeenCalled();
});

it('refuses placement when the rendered Add control still shows a known kind', async () => {
  const artifact = artifactRead();
  const { add, onPlace, user } = await openPicker(artifact);
  expect(add).toBeEnabled();
  Reflect.set(artifact, 'kind', 'model:v1');

  await user.click(add);

  expect(await screen.findByRole('alert')).toHaveTextContent('Unknown artifact kind');
  expect(onPlace).not.toHaveBeenCalled();
});
