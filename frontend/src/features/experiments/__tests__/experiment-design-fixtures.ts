import type { Factor } from '@/lib/api/endpoints/experiment-design';

export const id = 'ffffffff-1111-4222-8333-444444444444';
export const factor: Factor = {
  id,
  name: 'Temperature',
  kind: 'numeric',
  position: 1,
  retired_at: null,
  active_version: {
    id,
    version: 1,
    name: 'Temperature',
    kind: 'numeric',
    unit_id: null,
    dimensionless: true,
    levels: null,
  },
};
export const snapshot = {
  data: { factors: [factor], total: 1, limit: 20, offset: 0 },
  etag: `"experiment:${id}:1"`,
};
