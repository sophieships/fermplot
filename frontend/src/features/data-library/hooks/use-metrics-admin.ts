'use client';

import { useState } from 'react';
import { isMetricsAdmin } from '@/lib/metrics-admin';

export function useMetricsAdmin() {
  const [isAdmin] = useState(() => isMetricsAdmin());
  return isAdmin;
}
