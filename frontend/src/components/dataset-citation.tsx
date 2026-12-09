import type { components } from '@/lib/api/generated/openapi';

export function DatasetCitation({
  citation,
}: {
  citation?: components['schemas']['DatasetCitation'] | null;
}) {
  if (!citation) return null;

  return (
    <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
      {citation.authors.join(', ')} ({citation.year}). <cite>{citation.title}</cite>.{' '}
      {citation.publisher}.{' '}
      <a
        className="text-foreground underline underline-offset-4"
        href={`https://doi.org/${citation.doi}`}
      >
        {citation.doi}
      </a>
      . {citation.license}.
    </p>
  );
}
