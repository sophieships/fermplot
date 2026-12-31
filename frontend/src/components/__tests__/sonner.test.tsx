import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { toast } from '@/lib/toast';
import { ThemeProvider } from '../theme-provider';
import { Toaster } from '../ui/sonner';

const requested = Promise.withResolvers<void>();
const release = Promise.withResolvers<void>();

vi.mock('sonner', async (importOriginal) => {
  requested.resolve();
  await release.promise;
  return importOriginal<typeof import('sonner')>();
});

it('requests the toaster on mount and shows messages queued while it loads, newest first', async () => {
  render(
    <ThemeProvider>
      <Toaster />
    </ThemeProvider>
  );
  await requested.promise;
  toast.error('Unable to reach the server');
  toast.success('Connection restored');
  release.resolve();

  await screen.findByText('Connection restored');
  expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'Connection restored',
    'Unable to reach the server',
  ]);
});
