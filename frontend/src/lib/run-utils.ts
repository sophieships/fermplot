import type { components } from './api/generated/openapi';

export function seedBankLabel(link: components['schemas']['SeedLinkRead']) {
  return [
    link.bank,
    link.lot ? 'Lot ' + link.lot : 'lot not recorded',
    link.passage != null && 'Passage ' + link.passage,
  ]
    .filter(Boolean)
    .join(' · ');
}

export const EXPERIMENT_ID_LABEL_LENGTH = 8;

export function experimentIdLabel(experimentId: string): string {
  return experimentId.slice(0, EXPERIMENT_ID_LABEL_LENGTH);
}

export const DAYS_FROM_HOURS = 72;

// Days start at 72 h, not 24: a 48 h run read as `2 d` beside a 0–48 h chart axis (#896).
export function formatDuration(hours: number | undefined): string {
  if (hours === undefined || !Number.isFinite(hours)) return '--';
  if (hours < 1) return `${hours.toFixed(2)} h`;
  if (hours < 24) return `${hours.toFixed(1)} h`;
  if (hours < DAYS_FROM_HOURS) return `${Math.round(hours)} h`;
  const days = Math.floor(hours / 24);
  const remainder = Math.round(hours - days * 24);
  // 95.6 h is 3 d and 23.6 h; rounding the remainder on its own would print `3 d 24 h`.
  if (remainder === 24) return `${days + 1} d`;
  return remainder === 0 ? `${days} d` : `${days} d ${remainder} h`;
}
