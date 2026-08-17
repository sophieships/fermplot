import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { KeyboardShortcutsProvider, useKeyboardShortcuts } from '../keyboard-shortcuts-provider';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));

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

function renderProvider(): void {
  render(
    <KeyboardShortcutsProvider>
      <Probe />
    </KeyboardShortcutsProvider>
  );
}

describe('KeyboardShortcutsProvider', () => {
  it('toggles the search palette on ⌘K pressed outside an input', () => {
    renderProvider();
    expect(screen.getByText('palette closed')).toBeInTheDocument();

    fireEvent.keyDown(document.body, { key: 'k', metaKey: true });
    expect(screen.getByText('palette open')).toBeInTheDocument();

    fireEvent.keyDown(document.body, { key: 'k', metaKey: true });
    expect(screen.getByText('palette closed')).toBeInTheDocument();
  });

  // The palette input handles ⌘K and Esc itself precisely because the global handler
  // stays out of the way while the user is typing.
  it('ignores shortcuts typed inside an input', () => {
    renderProvider();

    fireEvent.keyDown(screen.getByLabelText('palette input'), { key: 'k', metaKey: true });
    expect(screen.getByText('palette closed')).toBeInTheDocument();
  });

  it('requires the platform modifier', () => {
    renderProvider();

    fireEvent.keyDown(document.body, { key: 'k' });
    expect(screen.getByText('palette closed')).toBeInTheDocument();
  });
});
