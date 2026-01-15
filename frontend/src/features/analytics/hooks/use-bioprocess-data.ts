import { useEffect, useState } from 'react';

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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!fileId) {
      setLoading(false);
      setData(null);
      setInterpolatedData(null);
      setError(null);
      return;
    }

    const fetchData = async () => {
      setLoading(true);
      setError(null);

      try {
        const response = await fetch(`/api/data/${fileId}`);
        if (!response.ok) {
          const errorData = await response.json().catch(() => ({}));
          throw new Error(
            errorData.detail || `Failed to fetch data: ${response.status} ${response.statusText}`
          );
        }

        const rawData: BioprocessData = await response.json();
        setData(rawData);

        try {
          const interpResponse = await fetch(`/api/data/${fileId}/interpolated?max_points=1000`);
          if (interpResponse.ok) {
            const interpData: InterpolatedData = await interpResponse.json();
            setInterpolatedData(interpData);
          }
        } catch (interpError) {
          console.warn('Could not fetch interpolated data:', interpError);
        }
      } catch (err: unknown) {
        const message = err instanceof Error ? err.message : 'Failed to fetch data';
        console.error('Error fetching bioprocess data:', err);
        setError(message);
        setData(null);
        setInterpolatedData(null);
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
    findVariable,
    getKeyVariables,
  };
}
