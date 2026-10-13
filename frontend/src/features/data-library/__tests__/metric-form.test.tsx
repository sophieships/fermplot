import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { MetricForm } from '../components/metric-form';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const mocks = vi.hoisted(() => ({ create: vi.fn() }));
vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { create: mocks.create } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

describe('MetricForm', () => {
  it('rejects a molar mass of 0 without sending the metric', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MetricForm open onOpenChange={vi.fn()} />
      </QueryClientProvider>
    );

    await userEvent.type(screen.getByLabelText('Display name'), 'Titer');
    await userEvent.type(screen.getByLabelText('Molar Mass (g/mol)'), '0');
    await userEvent.click(screen.getByRole('button', { name: 'Create metric' }));

    expect(screen.getByText('Molar mass must be greater than 0')).toBeInTheDocument();
    expect(mocks.create).not.toHaveBeenCalled();
  });
});
