const METRICS_ADMIN_TOKEN_STORAGE_KEY = 'metrics_admin_token';

export function getMetricsAdminToken(): string | null {
  if (typeof window === 'undefined') {
    return null;
  }

  try {
    return localStorage.getItem(METRICS_ADMIN_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function isMetricsAdmin(): boolean {
  return Boolean(getMetricsAdminToken());
}

export { METRICS_ADMIN_TOKEN_STORAGE_KEY };
