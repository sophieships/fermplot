"use client";

import { useAnalysis } from "../hooks/use-analysis";
import { useBioprocessData } from "../hooks/use-bioprocess-data";
import { AnalysisControls } from "./analysis-controls";
import { AnalysisResults } from "./analysis-results";

interface AnalysisSectionProps {
  fileId: string;
}

export function AnalysisSection({ fileId }: AnalysisSectionProps) {
  const { data: bioprocessData } = useBioprocessData(fileId);
  const { data: analysisData, loading, error, runAnalysis } = useAnalysis(fileId);

  return (
    <div className="space-y-6">
      <AnalysisControls
        fileId={fileId}
        loading={loading}
        hasData={!!analysisData}
        error={error}
        onRunAnalysis={runAnalysis}
        fileName={bioprocessData?.filename}
      />
      
      {analysisData && (
        <AnalysisResults
          data={analysisData}
          loading={loading}
          error={error}
        />
      )}
    </div>
  );
}