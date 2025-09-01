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
  metadata: Record<string, any>;
}

interface InterpolatedData {
  file_id: string;
  time_grid: number[];
  data: Record<string, number[]>;
  metadata: Record<string, any>;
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
        const BACKEND_URL = process.env.BACKEND_URL || 'http://localhost:8000';
        const response = await fetch(`${BACKEND_URL}/api/data/${fileId}`);
        if (!response.ok) {
          const errorData = await response.json().catch(() => ({}));
          throw new Error(errorData.detail || `Failed to fetch data: ${response.status} ${response.statusText}`);
        }
        
        const rawData: BioprocessData = await response.json();
        setData(rawData);

        // Also fetch interpolated data for smoother charts
        try {
          const interpResponse = await fetch(
            `${BACKEND_URL}/api/data/${fileId}/interpolated?max_points=1000`
          );
          if (interpResponse.ok) {
            const interpData: InterpolatedData = await interpResponse.json();
            setInterpolatedData(interpData);
          }
        } catch (interpError) {
          // Interpolated data is optional, don't fail the whole hook
          console.warn('Could not fetch interpolated data:', interpError);
        }

      } catch (err: any) {
        console.error('Error fetching bioprocess data:', err);
        setError(err.message || 'Failed to fetch data');
        setData(null);
        setInterpolatedData(null);
      } finally {
        setLoading(false);
      }
    };

    fetchData();
  }, [fileId]);

  // Helper function to find a variable by name pattern
  const findVariable = (namePattern: string) => {
    if (!data) return null;
    return data.variables.find(v => 
      v.variable_name.toLowerCase().includes(namePattern.toLowerCase()) ||
      v.variable_display_name.toLowerCase().includes(namePattern.toLowerCase())
    );
  };

  // Helper function to get key bioprocess variables
  const getKeyVariables = () => {
    if (!data) return {};

    return {
      od600: findVariable('od_600') || findVariable('od 600'),
      doPercent: findVariable('do') && findVariable('%') ? findVariable('do') : null,
      ph: findVariable('ph'),
      temperature: findVariable('temperature') || findVariable('temp'),
      glucose: findVariable('glucose'),
      product: findVariable('product'),
      biomass: findVariable('biomass') || findVariable('dry_cell_weight'),
    };
  };

  return { 
    data, 
    interpolatedData, 
    loading, 
    error,
    findVariable,
    getKeyVariables: getKeyVariables(),
  };
}