import type { SourceProfileMatch } from '@/lib/validation/source-profiles.schema';

type NextRevision = NonNullable<SourceProfileMatch['next_revision']>;

/** A partial match and the next revision of its profile that would read the file. */
export type Extension = { match: SourceProfileMatch; next: NextRevision };

/** The matches offered, a partial match being extended, or the full review of a new profile. */
export type MatchRoute = 'matches' | 'new' | Extension;

export type Opening = { extend: Extension } | { offer: SourceProfileMatch[] } | null;

export function extension(match: SourceProfileMatch): Extension | null {
  return match.kind === 'partial' && match.next_revision
    ? { match, next: match.next_revision }
    : null;
}

/** What a staged file opens on: its exact matches, else its partial ones, else a new profile. */
export function opening(route: MatchRoute, matches: readonly SourceProfileMatch[]): Opening {
  if (typeof route === 'object') return { extend: route };
  if (route === 'new') return null;
  const exact = matches.filter((match) => match.kind === 'exact');
  if (exact.length > 0) return { offer: exact };
  const partial = matches.flatMap((match) => extension(match) ?? []);
  const [only, ...others] = partial;
  if (only === undefined) return null;
  return others.length === 0 ? { extend: only } : { offer: partial.map(({ match }) => match) };
}
