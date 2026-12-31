import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type { SourceFileRefusal } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { PreviewBoundRefusalSchema } from '@/lib/validation/source-files.schema';
import type { RulePreview } from '../hooks/use-rule-preview';

const REASON_ID = 'layout-review-reason';

export function boundRefusal(error: unknown): SourceFileRefusal | null {
  if (!isAPIError(error)) return null;
  const parsed = PreviewBoundRefusalSchema.safeParse(error.body);
  if (!parsed.success) return null;
  const { code, message, ...context } = parsed.data.detail;
  return { code, message, context };
}

/** Why the readings shown cannot be approved yet, or null once they can. */
export function previewReason(rules: Pick<RulePreview, 'preview' | 'unitMissing'>): string | null {
  const { preview } = rules;
  if (preview.isError) {
    return boundRefusal(preview.error)
      ? 'The file is too large to preview.'
      : 'Retry the preview above.';
  }
  if (!preview.data || preview.isPlaceholderData || preview.isFetching) {
    return 'Reading the file under these answers…';
  }
  if (preview.data.preview.refusal?.code === 'clock_review_required')
    return 'Review the instrument clock.';
  if (preview.data.preview.refusal) return 'The file is refused under these answers.';
  return rules.unitMissing === null ? null : `Choose a unit for “${rules.unitMissing}”.`;
}

export function ReasonedButton({
  label,
  busy,
  reason,
  onClick,
}: {
  label: string;
  busy: boolean;
  reason: string | null;
  onClick: () => void;
}) {
  const shown = busy ? null : reason;
  return (
    <div className="space-y-2 text-center">
      <Button
        type="button"
        size="lg"
        disabled={busy || reason !== null}
        aria-describedby={shown ? REASON_ID : undefined}
        onClick={onClick}
      >
        {label}
      </Button>
      {shown && (
        <p id={REASON_ID} className="text-muted-foreground text-sm">
          {shown}
        </p>
      )}
    </div>
  );
}

export function CommandError({ error }: { error: string | null }) {
  return (
    error && (
      <Alert variant="error">
        <AlertDescription>{error}</AlertDescription>
      </Alert>
    )
  );
}
