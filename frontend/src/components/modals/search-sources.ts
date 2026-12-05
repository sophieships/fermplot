import {
  type Icon,
  IconChartHistogram,
  IconFlask,
  IconLayoutBoard,
  IconReport,
  IconRoute2,
  IconRulerMeasure,
} from '@tabler/icons-react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { CapabilityName } from '@/lib/validation/capabilities.schema';

const RECORD_RESULT_LIMIT = 5;

interface SearchHit {
  id: string;
  label: string;
  href: string;
  hint?: string;
}

interface SearchSource {
  id: string;
  title: string;
  icon: Icon;
  capability?: CapabilityName;
  list: (search: string, signal: AbortSignal) => Promise<SearchHit[]>;
}

export const SEARCH_SOURCES: readonly SearchSource[] = [
  {
    id: 'runs',
    title: 'Runs',
    icon: IconRoute2,
    list: async (search, signal) => {
      const { runs } = await runsAPI.list({ search, limit: 8 }, { signal });
      return runs.map((run) => ({
        id: run.id,
        label: run.name,
        href: `/runs/${run.id}`,
        hint: [run.status, run.program, run.campaign].filter(Boolean).join(' · '),
      }));
    },
  },
  {
    id: 'experiments',
    title: 'Experiments',
    icon: IconFlask,
    list: async (search, signal) => {
      const { experimentsAPI } = await import('@/lib/api/endpoints/experiments');
      const { experiments } = await experimentsAPI.list(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
      return experiments.map(({ id, name }) => ({ id, label: name, href: `/experiments/${id}` }));
    },
  },
  {
    id: 'metrics',
    title: 'Metrics',
    icon: IconRulerMeasure,
    list: async (search, signal) => {
      const { metricsAPI } = await import('@/lib/api/endpoints/metrics');
      const { metrics } = await metricsAPI.list({ search, limit: RECORD_RESULT_LIMIT }, { signal });
      return metrics.map(({ code, display_name }) => ({
        id: code,
        label: display_name,
        href: `/data-library/metrics?metric=${encodeURIComponent(code)}`,
      }));
    },
  },
  {
    id: 'boards',
    title: 'Boards',
    icon: IconLayoutBoard,
    capability: 'artifacts',
    list: async (search, signal) => {
      const { boardsAPI } = await import('@/lib/api/endpoints/boards');
      const { items } = await boardsAPI.list({ search, limit: RECORD_RESULT_LIMIT }, { signal });
      return items.map(({ id, title }) => ({ id, label: title, href: `/boards/${id}` }));
    },
  },
  {
    id: 'artifacts',
    title: 'Artifacts',
    icon: IconChartHistogram,
    capability: 'artifacts',
    list: async (search, signal) => {
      const { artifactsAPI } = await import('@/lib/api/endpoints/artifacts');
      const { items } = await artifactsAPI.list({ search, limit: RECORD_RESULT_LIMIT }, { signal });
      return items.map(({ id, title }) => ({ id, label: title, href: `/artifacts/${id}` }));
    },
  },
  {
    id: 'reports',
    title: 'Reports',
    icon: IconReport,
    capability: 'reports',
    list: async (search, signal) => {
      const { reportsAPI } = await import('@/lib/api/endpoints/reports');
      const { items } = await reportsAPI.list({ search, limit: RECORD_RESULT_LIMIT }, { signal });
      return items.map(({ id, title }) => ({ id, label: title, href: `/reports/${id}` }));
    },
  },
];
