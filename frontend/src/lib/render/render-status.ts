import type { RenderStatus } from './artifact-rendering';
import { QUALITY_META } from '@/lib/status';
import type { Quality } from '@/lib/validation/common.schema';

export function neutralStatus(label: string, detail: string | null = null): RenderStatus {
  return { tone: 'neutral', label, glyph: '•', detail };
}

export function cautionStatus(label: string, detail: string | null = null): RenderStatus {
  return { tone: 'caution', label, glyph: '!', detail };
}

export function blockedStatus(label: string, detail: string | null = null): RenderStatus {
  return { tone: 'blocked', label, glyph: '✕', detail };
}

export function qualityStatus(quality: Quality): RenderStatus {
  const meta = QUALITY_META[quality];
  return {
    tone: quality === 'good' ? 'neutral' : quality === 'suspect' ? 'caution' : 'blocked',
    label: meta.label,
    glyph: meta.glyph,
    detail: null,
  };
}
