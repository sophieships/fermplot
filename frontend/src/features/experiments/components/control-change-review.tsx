import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import type { ControlReview } from '../hooks/use-study-command';
import { controlLabel } from '../lib/analysis-plan-display';

export function ControlChangeReview({ review }: { review: ControlReview | null }) {
  if (!review) return null;
  return (
    <AlertDialog
      open
      onOpenChange={(open) => {
        if (!open) review.decide(false);
      }}
    >
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>Change the analysis plan control?</AlertDialogTitle>
          <AlertDialogDescription>
            Saving these changes records a new analysis plan revision.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <dl className="space-y-3 text-sm [overflow-wrap:anywhere]">
          <div>
            <dt className="font-medium">Current control</dt>
            <dd>{controlLabel(review.change.before)}</dd>
          </div>
          <div>
            <dt className="font-medium">After saving</dt>
            <dd>{controlLabel(review.change.after)}</dd>
          </div>
        </dl>
        {review.change.after.status === 'ambiguous' && (
          <p role="alert" className="text-warning text-sm">
            Control comparisons require the same planned value on every control unit for that
            factor.
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel>Back to editing</AlertDialogCancel>
          <AlertDialogAction onClick={() => review.decide(true)}>Save changes</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
