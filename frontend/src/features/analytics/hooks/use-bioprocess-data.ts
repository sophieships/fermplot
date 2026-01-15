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
        // Fetch raw data
        const response = await fetch(`/api/data/${fileId}`);
        if (!response.ok) {
          const errorData = await response.json().catch(() => ({}));
          throw new Error(
            errorData.detail || `Failed to fetch data: ${response.status} ${response.statusText}`
          );
        }

        const rawData: BioprocessData = await response.json();
        setData(rawData);

        // Also fetch interpolated data for smoother charts
        try {
          const interpResponse = await fetch(`/api/data/${fileId}/interpolated?max_points=1000`);
          if (interpResponse.ok) {
            const interpData: InterpolatedData = await interpResponse.json();
            setInterpolatedData(interpData);
          }
        } catch (interpError) {
          // Interpolated data is optional, don't fail the whole hook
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

  // Helper: normalize strings for robust fuzzy matching
  const normalize = (s: string) =>
    s
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();

  // Helper function to find a variable by loose name pattern
  const findVariable = (namePattern: string) => {
    if (!data) return null;
    const pat = normalize(namePattern);
    return (
      data.variables.find((v) => {
        const a = normalize(v.variable_name);
        const b = normalize(v.variable_display_name);
        return a.includes(pat) || b.includes(pat);
      }) || null
    );
  };

  // Helper: find variable by requiring all keywords to be present in name or display
  const findByKeywords = (keywords: string[]) => {
    if (!data) return null;
    return (
      data.variables.find((v) => {
        const a = normalize(v.variable_name);
        const b = normalize(v.variable_display_name);
        return keywords.every((k) => a.includes(k) || b.includes(k));
      }) || null
    );
  };

  // Helper function to get key bioprocess variables
  const getKeyVariables = () => {
    if (!data) return {} as const;

    // Helper to match more robustly against display names as well
    // const has = (v: TimeSeriesVariable | null, s: string) =>
    //   !!v && (v.variable_display_name.toLowerCase().includes(s) || v.variable_name.toLowerCase().includes(s));

    const od600 = findByKeywords(['od', '600']) || findVariable('od_600');
    const doPercent =
      findVariable('do (%)') || findByKeywords(['dissolved', 'oxygen']) || findVariable('do');
    const ph = findVariable('ph');
    const temperature = findVariable('temperature') || findVariable('temp');
    const glucose = findVariable('glucose');
    const product = findVariable('product');
    const biomass = findVariable('biomass') || findByKeywords(['dry', 'cell', 'weight']);

    return { od600, doPercent, ph, temperature, glucose, product, biomass } as const;
  };

  return {
    data,
    interpolatedData,
    loading,
    error,
    findVariable,
    getKeyVariables: getKeyVariables,
  };
}
