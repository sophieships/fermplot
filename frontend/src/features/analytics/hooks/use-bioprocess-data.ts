import { useEffect, useState } from 'react';
import { apiClient, isAPIError } from '@/lib/api';

interface TimeSeriesVariable {
  variable_name: string;
  variable_display_name: string;
  unit: string | null;
  times: number[];
  values: (number | null)[];
}

interface BioprocessData {
  file_id: string;
  filename: string;
  unified_time: number[];
  variables: TimeSeriesVariable[];
  metadata: Record<string, unknown>;
}

interface InterpolatedData {
  file_id: string;
  time_grid: number[];
  data: Record<string, number[]>;
  metadata: Record<string, unknown>;
}

export function useBioprocessData(fileId: string | null) {
  const [data, setData] = useState<BioprocessData | null>(null);
  const [interpolatedData, setInterpolatedData] = useState<InterpolatedData | null>(null);
  const [interpolatedError, setInterpolatedError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!fileId) {
      setLoading(false);
      setData(null);
      setInterpolatedData(null);
      setInterpolatedError(null);
      setError(null);
      return;
    }

    const fetchData = async () => {
      setLoading(true);
      setError(null);
      setInterpolatedError(null);

      try {
        const rawData = await apiClient.get<BioprocessData>(`/data/${fileId}`);
        setData(rawData);

        try {
          const interpData = await apiClient.get<InterpolatedData>(`/data/${fileId}/interpolated`, {
            params: { max_points: 1000 },
          });
          setInterpolatedData(interpData);
        } catch (interpError) {
          let interpMessage = 'Failed to fetch interpolated data';
          if (isAPIError(interpError)) {
            const body = interpError.body as { detail?: string } | undefined;
            interpMessage = body?.detail || interpError.message;
          } else if (interpError instanceof Error) {
            interpMessage = interpError.message;
          }
          console.warn('Could not fetch interpolated data:', interpError);
          setInterpolatedError(interpMessage);
        }
      } catch (err: unknown) {
        let message = 'Failed to fetch data';
        if (isAPIError(err)) {
          const body = err.body as { detail?: string } | undefined;
          message = body?.detail || err.message;
        } else if (err instanceof Error) {
          message = err.message;
        }
        console.error('Error fetching bioprocess data:', err);
        setError(message);
        setData(null);
        setInterpolatedData(null);
        setInterpolatedError(null);
      } finally {
        setLoading(false);
      }
    };

    fetchData();
  }, [fileId]);

  function normalize(s: string): string {
    return s
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
  }

  function findVariable(namePattern: string) {
    if (!data) return null;
    const pat = normalize(namePattern);
    return (
      data.variables.find((v) => {
        const a = normalize(v.variable_name);
        const b = normalize(v.variable_display_name);
        return a.includes(pat) || b.includes(pat);
      }) || null
    );
  }

  function findByKeywords(keywords: string[]) {
    if (!data) return null;
    return (
      data.variables.find((v) => {
        const a = normalize(v.variable_name);
        const b = normalize(v.variable_display_name);
        return keywords.every((k) => a.includes(k) || b.includes(k));
      }) || null
    );
  }

  function getKeyVariables() {
    if (!data) return {} as const;

    const od600 = findByKeywords(['od', '600']) || findVariable('od_600');
    const doPercent =
      findVariable('do (%)') || findByKeywords(['dissolved', 'oxygen']) || findVariable('do');
    const ph = findVariable('ph');
    const temperature = findVariable('temperature') || findVariable('temp');
    const glucose = findVariable('glucose');
    const product = findVariable('product');
    const biomass = findVariable('biomass') || findByKeywords(['dry', 'cell', 'weight']);

    return { od600, doPercent, ph, temperature, glucose, product, biomass } as const;
  }

  return {
    data,
    interpolatedData,
    loading,
    error,
    interpolatedError,
    findVariable,
    getKeyVariables,
  };
}
