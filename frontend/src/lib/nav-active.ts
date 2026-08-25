/**
 * Which navigation destination the current route belongs to.
 *
 * The longest matching destination wins, which is the whole point: `/analytics/compare`
 * matches both Analytics and Compare, and marking both active would say the reader is in
 * two places at once. A prefix only counts at a segment boundary, so `/runs` never claims
 * a hypothetical `/runs-archive`, and `/` — a prefix of everything — is only ever active
 * on itself.
 */
function matchesDestination(pathname: string, url: string): boolean {
  if (url === '/') return pathname === '/';
  return pathname === url || pathname.startsWith(`${url}/`);
}

/** The one url in `urls` that owns `pathname`, or null when none does. */
export function activeNavUrl(pathname: string, urls: Iterable<string>): string | null {
  let best: string | null = null;
  for (const url of urls) {
    if (!matchesDestination(pathname, url)) continue;
    if (best === null || url.length > best.length) best = url;
  }
  return best;
}
