'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { Card, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { compareHref } from '@/features/experiments/lib/experiment-utils';
import { METRICS_PARAM } from '@/features/runs/lib/metric-presets';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { authAPI } from '@/lib/api/endpoints/auth';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { isAPIError } from '@/lib/api/errors';
import { logError } from '@/lib/error-utils';
import type { ArtifactRead } from '@/lib/validation/artifacts.schema';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export const DEMO_UNAVAILABLE_MESSAGE = 'The demo is not available right now';
const TOO_MANY_MESSAGE = 'Too many attempts from this connection. Wait a minute and try again.';
const RUNS_HREF = '/runs';
const ARTIFACT_PAGE_MAX = 100;
const METRIC_PAGE_MAX = 200;

async function oldestOverlay(): Promise<ArtifactRead | null> {
  let oldest: ArtifactRead | null = null;
  let cursor: string | undefined;
  do {
    const page = await artifactsAPI.list({
      kind: 'timeseries:v1',
      state: 'active',
      limit: ARTIFACT_PAGE_MAX,
      cursor,
    });
    for (const artifact of page.items) {
      if (!oldest || artifact.created_at < oldest.created_at) oldest = artifact;
    }
    cursor = page.next_cursor ?? undefined;
  } while (cursor);
  return oldest;
}

async function metricCodes(metricIds: readonly string[]): Promise<string[]> {
  const wanted = new Set(metricIds);
  const codes = new Map<string, string>();
  for (let offset = 0; codes.size < wanted.size; offset += METRIC_PAGE_MAX) {
    const page = await metricsAPI.list({
      include_inactive: true,
      limit: METRIC_PAGE_MAX,
      offset,
    });
    for (const metric of page.metrics) {
      if (wanted.has(metric.id)) codes.set(metric.id, metric.code);
    }
    if (page.metrics.length < METRIC_PAGE_MAX) break;
  }
  return metricIds.flatMap((id) => codes.get(id) ?? []);
}

async function demoLandingHref(): Promise<string> {
  // The oldest overlay, not the newest: the demo authoring tool creates the lead overlay
  // first, and later overlays must not take the landing page from it.
  const lead = await oldestOverlay();
  if (!lead) return RUNS_HREF;
  const { data } = await artifactsAPI.get(lead.id);
  const spec = data.head_version?.spec;
  if (spec?.kind !== 'timeseries:v1') return RUNS_HREF;
  const { run_ids: runIds, metric_ids: metricIds } = spec.query;
  if (runIds.length < 2 || runIds.length > MAX_COMPARISON_RUNS) return RUNS_HREF;
  const href = compareHref(runIds);
  const codes = metricIds?.length ? await metricCodes(metricIds) : [];
  if (codes.length === 0) return href;
  return `${href}&${new URLSearchParams({ [METRICS_PARAM]: codes.join(',') }).toString()}`;
}

export function DemoEntry(): React.ReactElement {
  const router = useRouter();
  const { principal, isLoading, signIn } = useCurrentUser();
  const [failure, setFailure] = useState<string | null>(null);
  // One request per visit: development's double-mounted effect would otherwise open two
  // sessions and leave the first one's cookies overwritten.
  const started = useRef(false);

  useEffect(() => {
    if (isLoading || started.current) return;
    started.current = true;
    if (principal) {
      router.replace('/runs');
      return;
    }
    authAPI
      .startDemo()
      .then((demoPrincipal) => {
        signIn(demoPrincipal);
        return demoLandingHref()
          .catch((error: unknown) => {
            logError(error, { context: 'auth', operation: 'demoLanding' });
            return RUNS_HREF;
          })
          .then((href) => router.replace(href));
      })
      .catch((error: unknown) => {
        if (isAPIError(error) && error.status === 409) {
          router.replace('/runs');
          return;
        }
        setFailure(
          isAPIError(error) && error.status === 429 ? TOO_MANY_MESSAGE : DEMO_UNAVAILABLE_MESSAGE
        );
      });
  }, [isLoading, principal, router, signIn]);

  return (
    <Card>
      <CardHeader>
        <CardTitle role={failure ? 'alert' : 'status'}>
          {failure ?? 'Opening the demo workspace…'}
        </CardTitle>
      </CardHeader>
      {failure && (
        <CardFooter className="flex flex-col gap-3 text-sm">
          <Link href="/login" className="underline underline-offset-4">
            Sign in
          </Link>
          <Link href="/request-access" className="underline underline-offset-4">
            Request access
          </Link>
        </CardFooter>
      )}
    </Card>
  );
}
