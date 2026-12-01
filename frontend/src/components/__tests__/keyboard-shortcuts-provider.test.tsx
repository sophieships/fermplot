import { fireEvent, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';

import { KeyboardShortcutsProvider, useKeyboardShortcuts } from '../keyboard-shortcuts-provider';

vi.mock('@/components/ui/sidebar', () => ({ useSidebar: () => ({ toggleSidebar: vi.fn() }) }));

function Probe(): React.ReactElement {
  const { isModalOpen } = useKeyboardShortcuts();
  return (
    <>
      <p>{isModalOpen('search') ? 'palette open' : 'palette closed'}</p>
      <input aria-label="palette input" />
    </>
  );
}

async function renderProvider(): Promise<void> {
  await renderAt(
    '/',
    <KeyboardShortcutsProvider>
      <Probe />
    </KeyboardShortcutsProvider>
  );
}

describe('KeyboardShortcutsProvider', () => {
  it('toggles the search palette on ⌘K pressed outside an input', async () => {
    await renderProvider();
    expect(screen.getByText('palette closed')).toBeInTheDocument();

    fireEvent.keyDown(document.body, { key: 'k', metaKey: true });
    expect(screen.getByText('palette open')).toBeInTheDocument();

    fireEvent.keyDown(document.body, { key: 'k', metaKey: true });
    expect(screen.getByText('palette closed')).toBeInTheDocument();
  });

  it('ignores shortcuts typed inside an input', async () => {
    await renderProvider();

    fireEvent.keyDown(screen.getByLabelText('palette input'), { key: 'k', metaKey: true });
    expect(screen.getByText('palette closed')).toBeInTheDocument();
  });

  it('requires the platform modifier', async () => {
    await renderProvider();

    fireEvent.keyDown(document.body, { key: 'k' });
    expect(screen.getByText('palette closed')).toBeInTheDocument();
  });
});
