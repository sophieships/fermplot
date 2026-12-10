import {
  type Icon,
  IconChartHistogram,
  IconFile,
  IconFlask,
  IconLayoutBoard,
  IconReport,
  IconRoute2,
  IconRulerMeasure,
} from '@tabler/icons-react';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { SwitchableCapability } from '@/lib/validation/capabilities.schema';

const RECORD_RESULT_LIMIT = 5;

const requests = async () => (await import('./search-record-requests')).recordRequests;

interface SearchHit {
  id: string;
  label: string;
  href: string;
  hint?: string;
  icon?: Icon;
}

interface SearchSource {
  id: string;
  title: string;
  icon: Icon;
  capability?: SwitchableCapability;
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
      const { experiments } = await (await requests()).experiments(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
      return experiments.map(({ id, name }) => ({ id, label: name, href: `/experiments/${id}` }));
    },
  },
  {
    id: 'ingestions',
    title: 'Ingestions',
    icon: IconFile,
    list: async (search, signal) => {
      const { jobs } = await (await requests()).ingestions(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
      return jobs.flatMap(({ id, filename, run_id, run_name }): SearchHit[] => {
        if (!filename) return [];
        const hits: SearchHit[] = [
          { id, label: filename, href: `/data-library?ingestion=${encodeURIComponent(id)}` },
        ];
        if (run_id) {
          hits.push({
            id: `${id}:run`,
            label: `Run: ${run_name}`,
            href: `/runs/${run_id}`,
            icon: IconRoute2,
          });
        }
        return hits;
      });
    },
  },
  {
    id: 'metrics',
    title: 'Metrics',
    icon: IconRulerMeasure,
    list: async (search, signal) => {
      const { metrics } = await (await requests()).metrics(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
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
      const { items } = await (await requests()).boards(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
      return items.map(({ id, title }) => ({ id, label: title, href: `/boards/${id}` }));
    },
  },
  {
    id: 'artifacts',
    title: 'Artifacts',
    icon: IconChartHistogram,
    capability: 'artifacts',
    list: async (search, signal) => {
      const { items } = await (await requests()).artifacts(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
      return items.map(({ id, title }) => ({ id, label: title, href: `/artifacts/${id}` }));
    },
  },
  {
    id: 'reports',
    title: 'Reports',
    icon: IconReport,
    capability: 'reports',
    list: async (search, signal) => {
      const { items } = await (await requests()).reports(
        { search, limit: RECORD_RESULT_LIMIT },
        { signal }
      );
      return items.map(({ id, title }) => ({ id, label: title, href: `/reports/${id}` }));
    },
  },
];
