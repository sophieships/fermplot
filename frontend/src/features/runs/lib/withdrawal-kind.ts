import type { WithdrawalKind } from '@/lib/api/endpoints/samples';

export const WITHDRAWAL_KIND_LABELS = {
  analytical_sample: 'Analytical sample',
  partial_harvest: 'Partial harvest',
  final_harvest: 'Final harvest',
} satisfies Record<WithdrawalKind, string>;
