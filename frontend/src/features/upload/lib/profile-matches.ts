import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';

type Profile = SourceProfileMatch['profile'];

export type MatchRoute = 'matches' | 'new' | Profile;

export type Opening =
  | { extend: Profile; match: SourceProfileMatch | undefined }
  | { offer: SourceProfileMatch[] }
  | null;

/** A chosen profile stays selected while each table inspection supplies its own replacement. */
export function opening(route: MatchRoute, matches: readonly SourceProfileMatch[]): Opening {
  if (route === 'new') return null;
  const partial = matches.filter(
    (match) => (match.kind === 'partial' || match.kind === 'series_review') && match.next_revision
  );
  if (typeof route === 'object') {
    return { extend: route, match: partial.find((match) => match.profile.id === route.id) };
  }
  const exact = matches.filter((match) => match.kind === 'exact');
  if (exact.length > 0) {
    return { offer: [...exact, ...partial.filter((match) => match.kind === 'series_review')] };
  }
  if (partial.length === 0) return null;
  return partial.length === 1
    ? { extend: partial[0].profile, match: partial[0] }
    : { offer: partial };
}
