import { useCallback, useEffect, useState } from 'react';

interface GrowthRateAnalysis {
  growth_rate: number | null;
  r_squared: number;
  exponential_phase: [number, number];
  doubling_time: number | null;
  variable_used: string;
  error?: string;
}

interface YieldAnalysis {
  yield: number;
  substrate_consumed: number;
  product_formed: number;
  product_variable: string;
  substrate_variable: string;
  error?: string;
}

interface PeakData {
  peak_indices: number[];
  peak_times: number[];
  peak_values: number[];
}

interface PeaksAnalysis {
  [variableName: string]: PeakData;
}

interface AnalysisResult {
  file_id: string;
  filename: string;
  analyses: {
    growth_rate?: GrowthRateAnalysis;
    yield?: YieldAnalysis;
    peaks?: PeaksAnalysis;
  };
}

export function useAnalysis(fileId: string | null) {
  const [data, setData] = useState<AnalysisResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runAnalysis = useCallback(async () => {
    if (!fileId) {
      setError('No file ID provided');
      return;
    }

    setLoading(true);
    setError(null);
    
    try {
      const response = await fetch(`/api/analyze/${fileId}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
      });
      
      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || `Analysis failed: ${response.status} ${response.statusText}`);
      }
      
      const result: AnalysisResult = await response.json();
      setData(result);
      
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to run analysis';
      console.error('Error running analysis:', err);
      setError(message);
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [fileId]);

  // Auto-run analysis when fileId changes
  useEffect(() => {
    if (fileId) {
      runAnalysis();
    } else {
      setData(null);
      setError(null);
    }
  }, [fileId, runAnalysis]);

  // Helper function to format growth rate results
  const getGrowthRateText = (growthRate: GrowthRateAnalysis) => {
    if (growthRate.error || !growthRate.growth_rate) {
      return 'Growth rate could not be calculated';
    }
    
    return `μ = ${growthRate.growth_rate.toFixed(3)} h⁻¹ (R² = ${growthRate.r_squared.toFixed(3)})`;
  };

  // Helper function to format yield results
  const getYieldText = (yieldData: YieldAnalysis) => {
    if (yieldData.error) {
      return 'Yield could not be calculated';
    }
    
    return `Y = ${yieldData.yield.toFixed(3)} g/g`;
  };

  // Helper function to get peak count
  const getPeakCount = (peaksData: PeaksAnalysis) => {
    const totalPeaks = Object.values(peaksData).reduce(
      (sum, peaks) => sum + peaks.peak_times.length, 
      0
    );
    return totalPeaks;
  };

  return { 
    data, 
    loading, 
    error,
    runAnalysis,
    getGrowthRateText,
    getYieldText,
    getPeakCount,
  };
}
