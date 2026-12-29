import { focusManager } from '@tanstack/react-query';
import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/__tests__/test-utils';
import {
  PROFILE_ID,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfile } from '@/lib/api/endpoints/source-profiles';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { APIError } from '@/lib/api/errors';
import SourceProfileView from '../source-profile-view';
import SourceProfilesView from '../source-profiles-view';

const auth = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/lib/api/endpoints/source-profiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/endpoints/source-profiles')>()),
  sourceProfilesAPI: { list: vi.fn(), get: vi.fn(), retire: vi.fn() },
}));
const signedInAs = () => ({ role: auth.role });

const RETIRED_ID = '88888888-8888-4888-8888-888888888888';
const MOMENT = '2026-11-15T10:00:00Z';

function summary(id: string, name: string, retiredAt: string | null = null) {
  return {
    id,
    name,
    record_revision: 1,
    created_by: 'Sam Tech',
    created_at: MOMENT,
    retired_at: retiredAt,
    latest_approved_revision_id: null,
  };
}

function withRevisions(): SourceProfile {
  return {
    ...sourceProfile(),
    record_revision: 3,
    latest_approved_revision_id: REVISION_ID,
    revisions: [
      {
        ...sourceProfile().revisions[0],
        id: '99999999-9999-4999-8999-999999999990',
        revision_number: 2,
        state: 'proposed',
        example_timezone: 'UTC',
        proposed_by: 'Sam Tech',
        proposed_at: MOMENT,
        decided_by: null,
        decided_at: null,
        source_count: 0,
      },
      {
        ...sourceProfile().revisions[0],
        id: REVISION_ID,
        revision_number: 1,
        state: 'approved',
        example_timezone: 'UTC',
        proposed_by: 'Sam Tech',
        proposed_at: MOMENT,
        decided_by: 'Dana Lead',
        decided_at: MOMENT,
        source_count: 7,
      },
    ],
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  auth.role = 'technician';
});

describe('source profiles list', () => {
  it('lists every profile, marks the retired one and pages on', async () => {
    vi.mocked(sourceProfilesAPI.list)
      .mockResolvedValueOnce({
        schema_version: 1,
        items: [summary(PROFILE_ID, 'Bioreactor export')],
        next_cursor: 'next',
      })
      .mockResolvedValueOnce({
        schema_version: 1,
        items: [summary(RETIRED_ID, 'Old HPLC', MOMENT)],
        next_cursor: null,
      });

    await renderWithProviders(<SourceProfilesView />, { auth: signedInAs });

    const link = await screen.findByRole('link', { name: 'Bioreactor export' });
    expect(link).toHaveAttribute('href', `/data-library/source-profiles/${PROFILE_ID}`);
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }));

    const retired = (await screen.findByRole('link', { name: 'Old HPLC' })).closest('tr');
    expect(within(retired as HTMLElement).getByText('Retired')).toBeInTheDocument();
    expect(sourceProfilesAPI.list).toHaveBeenLastCalledWith(
      { limit: 25, cursor: 'next' },
      expect.anything()
    );
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();
  });

  it('shows why the list failed and loads it again on retry', async () => {
    vi.mocked(sourceProfilesAPI.list)
      .mockRejectedValueOnce(new Error('Profile list unavailable'))
      .mockResolvedValueOnce({
        schema_version: 1,
        items: [summary(PROFILE_ID, 'Bioreactor export')],
        next_cursor: null,
      });

    await renderWithProviders(<SourceProfilesView />, { auth: signedInAs });

    expect(await screen.findByText('Profile list unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Bioreactor export' })).toBeInTheDocument();
  });

  it('keeps the loaded profiles when the next page fails and fetches that page on retry', async () => {
    vi.mocked(sourceProfilesAPI.list)
      .mockResolvedValueOnce({
        schema_version: 1,
        items: [summary(PROFILE_ID, 'Bioreactor export')],
        next_cursor: 'next',
      })
      .mockRejectedValueOnce(new Error('Next page unavailable'))
      .mockResolvedValueOnce({
        schema_version: 1,
        items: [summary(RETIRED_ID, 'Old HPLC', MOMENT)],
        next_cursor: null,
      });

    await renderWithProviders(<SourceProfilesView />, { auth: signedInAs });
    await userEvent.click(await screen.findByRole('button', { name: 'Load more' }));

    expect(await screen.findByText('Next page unavailable')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Bioreactor export' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Old HPLC' })).toBeInTheDocument();
    expect(sourceProfilesAPI.list).toHaveBeenLastCalledWith(
      { limit: 25, cursor: 'next' },
      expect.anything()
    );
  });

  it('says when the workspace has no profile', async () => {
    vi.mocked(sourceProfilesAPI.list).mockResolvedValue({
      schema_version: 1,
      items: [],
      next_cursor: null,
    });

    await renderWithProviders(<SourceProfilesView />, { auth: signedInAs });

    expect(await screen.findByText('No source profiles.')).toBeInTheDocument();
  });
});

describe('source profile detail', () => {
  it('shows each revision with its state and the sources read under it', async () => {
    vi.mocked(sourceProfilesAPI.get).mockResolvedValue(withRevisions());

    await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });

    expect(await screen.findByRole('heading', { name: 'Bioreactor export' })).toBeInTheDocument();
    const [, second, first] = screen.getAllByRole('row');
    expect(
      within(second)
        .getAllByRole('cell')
        .map((cell) => cell.textContent)
    ).toEqual(['2', 'Proposed', '0', expect.stringContaining('Sam Tech'), '', 'Review']);
    expect(within(second).getByRole('link', { name: 'Review' })).toHaveAttribute(
      'href',
      `/data-library/source-profiles/${PROFILE_ID}?revision=99999999-9999-4999-8999-999999999990`
    );
    expect(
      within(first)
        .getAllByRole('cell')
        .map((cell) => cell.textContent)
    ).toEqual([
      '1',
      'Approved',
      '7',
      expect.stringContaining('Sam Tech'),
      expect.stringContaining('Dana Lead'),
      'Batch ingest',
    ]);
    expect(within(first).getByRole('link', { name: 'Batch ingest' })).toHaveAttribute(
      'href',
      `/data-library/source-profiles/${PROFILE_ID}/batch?revision=${REVISION_ID}`
    );
  });

  it('shows why the profile failed to load and loads it again on retry', async () => {
    vi.mocked(sourceProfilesAPI.get)
      .mockRejectedValueOnce(new Error('Profile unavailable'))
      .mockResolvedValue(withRevisions());

    await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });

    expect(await screen.findByText('Profile unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('heading', { name: 'Bioreactor export' })).toBeInTheDocument();
  });

  it.each(['technician', 'viewer'])(
    'shows stale approved revisions and limits repair for a %s',
    async (role) => {
      auth.role = role;
      const profile = withRevisions();
      const approved = profile.revisions[1];
      const stale = {
        ...approved,
        stale_rules: [
          { channel: 'OD 600', metric_id: PROFILE_ID, unit_id: null, stale: ['metric'] },
        ],
      } satisfies typeof approved;
      const pinned = {
        ...stale,
        id: '33333333-3333-4333-8333-333333333333',
        revision_number: 3,
        pinned_source_count: 1,
      };
      vi.mocked(sourceProfilesAPI.get).mockResolvedValue({
        ...profile,
        revisions: [
          {
            ...stale,
            id: '66666666-6666-4666-8666-666666666666',
            revision_number: 5,
            state: 'proposed',
          },
          { ...approved, id: '44444444-4444-4444-8444-444444444445', revision_number: 4 },
          pinned,
          { ...stale, id: '22222222-2222-4222-8222-222222222222', revision_number: 2 },
          stale,
        ],
      });

      await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });
      await screen.findByRole('heading', { name: 'Bioreactor export' });
      const [, proposed, fresh, used, unused, latest] = screen.getAllByRole('row');
      for (const row of [proposed, fresh]) expect(row).not.toHaveTextContent('Rules out of date');
      for (const row of [used, unused, latest]) expect(row).toHaveTextContent('Rules out of date');
      const links = screen.queryAllByRole('link', { name: 'Review again' });
      expect(links.map((link) => link.getAttribute('href'))).toEqual(
        role === 'technician'
          ? [
              `/data-library/source-profiles/${PROFILE_ID}/repair?revision=${pinned.id}`,
              `/data-library/source-profiles/${PROFILE_ID}/repair?revision=${REVISION_ID}`,
            ]
          : []
      );
    }
  );

  it('closes retirement confirmation when the profile gains a revision', async () => {
    vi.mocked(sourceProfilesAPI.get)
      .mockResolvedValueOnce(sourceProfile())
      .mockResolvedValue(withRevisions());
    await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });
    const trigger = await screen.findByRole('button', { name: 'Retire' });
    await userEvent.click(trigger);
    expect(screen.getByRole('alertdialog')).toBeVisible();

    await act(async () => focusManager.onFocus());
    await screen.findByText('Approved');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(sourceProfilesAPI.retire).not.toHaveBeenCalled();
    await userEvent.click(trigger);
    expect(screen.getByRole('button', { name: 'Retire profile' })).toBeEnabled();
  });

  it('retires the profile after confirmation with an idempotency key', async () => {
    vi.mocked(sourceProfilesAPI.get)
      .mockResolvedValueOnce(withRevisions())
      .mockResolvedValue({ ...withRevisions(), retired_at: MOMENT });
    vi.mocked(sourceProfilesAPI.retire).mockResolvedValue(
      profileReceipt('source_profiles.retire', 'source_profile', PROFILE_ID)
    );

    await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });

    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }));
    expect(sourceProfilesAPI.retire).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Retire profile' }));

    expect(sourceProfilesAPI.retire).toHaveBeenCalledWith(PROFILE_ID, expect.any(String));
    expect(await screen.findByText('Retired')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retire' })).not.toBeInTheDocument();
  });

  it('says why a retire was refused', async () => {
    vi.mocked(sourceProfilesAPI.get).mockResolvedValue(withRevisions());
    vi.mocked(sourceProfilesAPI.retire).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'source_profile_retired' } })
    );

    await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });

    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }));
    await userEvent.click(screen.getByRole('button', { name: 'Retire profile' }));

    expect(await screen.findByText('This profile is retired.')).toBeInTheDocument();
  });

  it('offers a viewer no retire or batch control', async () => {
    auth.role = 'viewer';
    vi.mocked(sourceProfilesAPI.get).mockResolvedValue(withRevisions());

    await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });

    await screen.findByRole('heading', { name: 'Bioreactor export' });
    expect(screen.queryByRole('button', { name: 'Retire' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Batch ingest' })).not.toBeInTheDocument();
  });
});

it('shows an unrecognized revision state without offering batch ingestion', async () => {
  const profile = sourceProfile();
  Reflect.set(profile.revisions[0], 'state', 'superseded');
  vi.mocked(sourceProfilesAPI.get).mockResolvedValue(profile);

  await renderWithProviders(<SourceProfileView profileId={PROFILE_ID} />, { auth: signedInAs });

  expect(await screen.findByText('Unknown revision state')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Batch ingest' })).toBeNull();
});
