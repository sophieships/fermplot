import type { RunDataSource } from '@/lib/api/endpoints/data-sources';
import { formatTimestampIn } from '@/lib/format-timestamp';

export function ClockReviewNote({ review }: { review: RunDataSource['clock_review'] }) {
  if (!review) return null;
  const recorded = formatTimestampIn(review.recorded_at, 'UTC', { seconds: true });
  return (
    <p className="text-sm">
      {review.start_at === null
        ? `Recorded dates confirmed from row ${review.row} (${recorded}).`
        : `Clock corrected from row ${review.row}. ${recorded} → ${formatTimestampIn(review.start_at, 'UTC', { seconds: true })} (${review.shift_seconds} s).`}
    </p>
  );
}
