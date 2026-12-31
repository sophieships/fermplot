import { cleanup, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { stubAppApi } from './app-api';
import { type ApiFetchStub, refusal } from './fetch-stub';
import { renderAppAt } from './memory-router';

let api: ApiFetchStub;

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  vi.spyOn(console, 'warn').mockImplementation(() => undefined);
  api = stubAppApi();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('shows a failed query as a load error with retry, inside a usable shell', async () => {
  api.on('get', '/api/report-publications', refusal(500, 'Reports are offline'));
  const user = userEvent.setup();
  renderAppAt('/reports');

  expect(await screen.findByRole('alert')).toHaveTextContent('Reports are offline');
  expect(screen.getByRole('link', { name: 'Dashboard' })).toBeInTheDocument();

  api.on('get', '/api/report-publications', { schema_version: 1, items: [], next_cursor: null });
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  expect(
    await screen.findByText('No report has been published in this workspace yet.')
  ).toBeInTheDocument();
});

it('keeps the shell usable when a view throws while rendering', async () => {
  // An item the contract does not allow, so the real table throws as it renders.
  api.on('get', /^\/api\/report-publications$/, { items: [null], next_cursor: null });
  const user = userEvent.setup();
  renderAppAt('/reports');

  expect(await screen.findByText('This page is temporarily unavailable')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled();
  expect(screen.queryByText(/Cannot read properties of null/)).toBeNull();

  await user.click(screen.getByRole('link', { name: 'Dashboard' }));
  const main = within(await screen.findByRole('main'));
  expect(await main.findByRole('heading', { level: 1, name: 'Dashboard' })).toBeInTheDocument();
  expect(screen.queryByText('This page is temporarily unavailable')).not.toBeInTheDocument();
});
