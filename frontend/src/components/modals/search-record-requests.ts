import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { reportsAPI } from '@/lib/api/endpoints/reports';

export const recordRequests = {
  experiments: experimentsAPI.list,
  metrics: metricsAPI.list,
  boards: boardsAPI.list,
  artifacts: artifactsAPI.list,
  reports: reportsAPI.list,
};
