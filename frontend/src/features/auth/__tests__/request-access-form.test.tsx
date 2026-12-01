import { cleanup, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { RequestAccessForm } from '../components/request-access-form';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { requestAccess: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

async function fill() {
  await userEvent.type(screen.getByLabelText('Name'), 'Ada Lovelace');
  await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com');
  await userEvent.type(screen.getByLabelText(/Organization/), 'Acme Bio');
  await userEvent.type(screen.getByLabelText(/What do you want to test/), 'Comparisons');
}

describe('RequestAccessForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it('posts the request and shows the received state', async () => {
    vi.mocked(authAPI.requestAccess).mockResolvedValue({ status: 'received' });
    await renderAt('/', <RequestAccessForm />);

    await fill();
    await userEvent.click(screen.getByRole('button', { name: 'Request access' }));

    expect(authAPI.requestAccess).toHaveBeenCalledWith({
      email: 'ada@example.com',
      display_name: 'Ada Lovelace',
      organization: 'Acme Bio',
      reason: 'Comparisons',
    });
    expect(await screen.findByText(/request received/i)).toBeInTheDocument();
    expect(screen.getByText(/ada@example.com/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it('sends null for the optional fields when they are blank', async () => {
    vi.mocked(authAPI.requestAccess).mockResolvedValue({ status: 'received' });
    await renderAt('/', <RequestAccessForm />);

    await userEvent.type(screen.getByLabelText('Name'), 'Ada');
    await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Request access' }));

    expect(authAPI.requestAccess).toHaveBeenCalledWith({
      email: 'ada@example.com',
      display_name: 'Ada',
      organization: null,
      reason: null,
    });
  });

  it('shows a retry-later message on 429 and keeps the form', async () => {
    vi.mocked(authAPI.requestAccess).mockRejectedValue(new APIError(429, 'Too Many Requests'));
    await renderAt('/', <RequestAccessForm />);

    await fill();
    await userEvent.click(screen.getByRole('button', { name: 'Request access' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/wait a minute/i);
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');
  });
});
