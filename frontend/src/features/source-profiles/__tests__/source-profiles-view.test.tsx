import { focusManager } from '@tanstack/react-query';
import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import {
  PROFILE_ID,
  profileReceipt,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfile } from '@/lib/api/endpoints/source-profiles';
import SourceProfileView from '../source-profile-view';
import SourceProfilesView from '../source-profiles-view';
import { key, routes } from './profile-api-stub';

type Role = 'technician' | 'viewer';

let api: ReturnType<typeof stubApiFetch>;

const openList = () => renderApp(<SourceProfilesView />, { auth: { role: 'technician' } });
const openProfile = (role: Role = 'technician') =>
  renderApp(<SourceProfileView profileId={PROFILE_ID} />, { auth: { role } });
const retires = () => api.requestsTo('post', '/api/source-profiles/{profile_id}/retire');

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

function page(items: ReturnType<typeof summary>[], next_cursor: string | null = null) {
  return { schema_version: 1 as const, items, next_cursor };
}

const FIRST_PAGE = page([summary(PROFILE_ID, 'Bioreactor export')], 'next');
const LAST_PAGE = page([summary(RETIRED_ID, 'Old HPLC', MOMENT)]);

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
  api = stubApiFetch();
});

describe('source profiles list', () => {
  it('lists every profile, marks the retired one and pages on', async () => {
    api.on('get', '/api/source-profiles', inTurn(FIRST_PAGE, LAST_PAGE));

    await openList();

    const link = await screen.findByRole('link', { name: 'Bioreactor export' });
    expect(link).toHaveAttribute('href', `/data-library/source-profiles/${PROFILE_ID}`);
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }));

    const retired = (await screen.findByRole('link', { name: 'Old HPLC' })).closest('tr');
    expect(within(retired as HTMLElement).getByText('Retired')).toBeInTheDocument();
    expect(Object.fromEntries(api.lastRequest('get', '/api/source-profiles').query)).toEqual({
      limit: '25',
      cursor: 'next',
    });
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();
  });

  it('shows why the list failed and loads it again on retry', async () => {
    api.on(
      'get',
      '/api/source-profiles',
      inTurn(refusal(500, 'Profile list unavailable'), FIRST_PAGE)
    );

    await openList();

    expect(await screen.findByText('Profile list unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Bioreactor export' })).toBeInTheDocument();
  });

  it('keeps the loaded profiles when the next page fails and fetches that page on retry', async () => {
    api.on(
      'get',
      '/api/source-profiles',
      inTurn(FIRST_PAGE, refusal(500, 'Next page unavailable'), LAST_PAGE)
    );

    await openList();
    await userEvent.click(await screen.findByRole('button', { name: 'Load more' }));

    expect(await screen.findByText('Next page unavailable')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Bioreactor export' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Old HPLC' })).toBeInTheDocument();
    expect(Object.fromEntries(api.lastRequest('get', '/api/source-profiles').query)).toEqual({
      limit: '25',
      cursor: 'next',
    });
  });

  it('says when the workspace has no profile', async () => {
    api.on('get', '/api/source-profiles', page([]));

    await openList();

    expect(await screen.findByRole('link', { name: 'Upload an example file' })).toHaveAttribute(
      'href',
      '/upload'
    );
  });
});

describe('source profile detail', () => {
  it('shows each revision with its state and the sources read under it', async () => {
    api.on('get', routes.profile, withRevisions());

    await openProfile();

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
    api.on('get', routes.profile, inTurn(refusal(500, 'Profile unavailable'), withRevisions()));

    await openProfile();

    expect(await screen.findByText('Profile unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('heading', { name: 'Bioreactor export' })).toBeInTheDocument();
  });

  it.each<Role>(['technician', 'viewer'])(
    'shows stale approved revisions and limits repair for a %s',
    async (role) => {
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
      api.on('get', routes.profile, {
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

      await openProfile(role);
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
    api.on('get', routes.profile, inTurn(sourceProfile(), withRevisions()));
    await openProfile();
    const trigger = await screen.findByRole('button', { name: 'Retire' });
    await userEvent.click(trigger);
    expect(screen.getByRole('alertdialog')).toBeVisible();

    await act(async () => focusManager.onFocus());
    await screen.findByText('Approved');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(retires()).toEqual([]);
    await userEvent.click(trigger);
    expect(screen.getByRole('button', { name: 'Retire profile' })).toBeEnabled();
  });

  it('retires the profile after confirmation with an idempotency key', async () => {
    api.on(
      'get',
      routes.profile,
      inTurn(withRevisions(), { ...withRevisions(), retired_at: MOMENT })
    );
    api.on(
      'post',
      '/api/source-profiles/{profile_id}/retire',
      profileReceipt('source_profiles.retire', 'source_profile', PROFILE_ID)
    );

    await openProfile();

    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }));
    expect(retires()).toEqual([]);
    await userEvent.click(screen.getByRole('button', { name: 'Retire profile' }));

    expect(await screen.findByText('Retired')).toBeInTheDocument();
    expect(retires()).toHaveLength(1);
    expect(retires()[0].pathParams).toEqual({ profile_id: PROFILE_ID });
    expect(key(retires()[0])).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Retire' })).not.toBeInTheDocument();
  });

  it('says why a retire was refused', async () => {
    api.on('get', routes.profile, withRevisions());
    api.on(
      'post',
      '/api/source-profiles/{profile_id}/retire',
      refusal(409, { code: 'source_profile_retired' })
    );

    await openProfile();

    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }));
    await userEvent.click(screen.getByRole('button', { name: 'Retire profile' }));

    expect(
      await screen.findByText('This profile is retired. Choose an active profile.')
    ).toBeInTheDocument();
  });

  it('offers a viewer no retire or batch control', async () => {
    api.on('get', routes.profile, withRevisions());

    await openProfile('viewer');

    await screen.findByRole('heading', { name: 'Bioreactor export' });
    expect(screen.queryByRole('button', { name: 'Retire' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Batch ingest' })).not.toBeInTheDocument();
  });
});

it('shows an unrecognized revision state without offering batch ingestion', async () => {
  const profile = sourceProfile();
  Reflect.set(profile.revisions[0], 'state', 'superseded');
  api.on('get', routes.profile, profile);

  await openProfile();

  expect(await screen.findByText('Unknown revision state')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Batch ingest' })).toBeNull();
});
