// A prefix counts only at a segment boundary, so `/runs` never claims `/runs-archive`, and
// `/` is active only on itself.
function matchesDestination(pathname: string, url: string): boolean {
  if (url === '/') return pathname === '/';
  return pathname === url || pathname.startsWith(`${url}/`);
}

/** The longest matching url in `urls`: `/analytics/compare` matches both Analytics and Compare. */
export function activeNavUrl(pathname: string, urls: Iterable<string>): string | null {
  let best: string | null = null;
  for (const url of urls) {
    if (!matchesDestination(pathname, url)) continue;
    if (best === null || url.length > best.length) best = url;
  }
  return best;
}
