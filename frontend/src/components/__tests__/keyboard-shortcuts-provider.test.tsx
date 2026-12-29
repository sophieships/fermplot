import { fireEvent, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { SidebarProvider } from '@/components/ui/sidebar';
import { KeyboardShortcutsProvider, useKeyboardShortcuts } from '../keyboard-shortcuts-provider';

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
    <SidebarProvider>
      <KeyboardShortcutsProvider>
        <Probe />
      </KeyboardShortcutsProvider>
    </SidebarProvider>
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
