'use client';

import { ArtifactEvidence } from '@/features/artifacts/components/artifact-evidence';
import { useChartTheme } from '@/lib/chart-theme';
import { formatTimestamp } from '@/lib/format-timestamp';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import { PUBLICATION_RENDER_OPTIONS, type PublicationItem } from '@/lib/validation/reports.schema';

export function FrozenItem({ item }: { item: PublicationItem }) {
  const theme = useChartTheme();
  const rendered = renderStoredPayload(
    item.payload,
    item.title,
    { ...PUBLICATION_RENDER_OPTIONS, theme },
    {
      profile: item.captured_renderer_profile,
      build: item.captured_renderer_build,
    }
  );
  return (
    <section
      id={`item-${item.item_key}`}
      aria-label={item.title}
      className="min-w-0 space-y-4 border-t pt-6"
      style={{ breakBefore: item.layout.page_break_before ? 'page' : 'auto' }}
    >
      <h2 className="text-xl font-medium">{item.title}</h2>
      {item.author ? (
        <p className="text-muted-foreground text-sm">
          {item.author.actor_name} ·{' '}
          {item.authorship === 'agent' || item.author.credential_kind === 'delegated'
            ? 'Draft interpretation by an agent'
            : 'Authored by a person'}
        </p>
      ) : null}
      {rendered.supported ? (
        <ArtifactEvidence rendering={rendered.rendering} render={PUBLICATION_RENDER_OPTIONS} />
      ) : (
        <p role="alert">{rendered.reason} The frozen evidence is retained.</p>
      )}
      {item.caption ? <p className="text-sm leading-relaxed">{item.caption}</p> : null}
      {item.coverage ? (
        <p className="text-sm">
          Coverage: {item.coverage.cells_with_result} of {item.coverage.cells} cells have results;{' '}
          {item.coverage.cells_missing} missing.
        </p>
      ) : null}
      {item.warnings.length > 0 ? (
        <ul aria-label="Frozen warnings" className="list-disc pl-5 text-sm">
          {item.warnings.map((warning, index) => (
            <li key={index}>{warning.message}</li>
          ))}
        </ul>
      ) : null}
      {item.citations.length > 0 ? (
        <ul aria-label="Citations" className="space-y-2 text-sm">
          {item.citations.map((citation) => (
            <li key={citation.evidence_item_key}>
              <a className="text-primary underline" href={`#item-${citation.evidence_item_key}`}>
                {citation.label ?? citation.evidence_item_key}
              </a>
            </li>
          ))}
        </ul>
      ) : null}
      <p className="text-muted-foreground text-sm">
        Captured <time dateTime={item.captured_at}>{formatTimestamp(item.captured_at)}</time>
      </p>
    </section>
  );
}
