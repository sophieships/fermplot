"use client";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Play, RefreshCw, FlaskConical, CheckCircle, XCircle, Clock } from "lucide-react";

interface AnalysisControlsProps {
  fileId: string | null;
  loading: boolean;
  hasData: boolean;
  error: string | null;
  onRunAnalysis: () => void;
  fileName?: string;
}

export function AnalysisControls({ 
  fileId, 
  loading, 
  hasData, 
  error, 
  onRunAnalysis, 
  fileName 
}: AnalysisControlsProps) {
  const getStatusBadge = () => {
    if (loading) {
      return (
        <Badge variant="secondary" className="animate-pulse">
          <Clock className="h-3 w-3 mr-1" />
          Running...
        </Badge>
      );
    }
    
    if (error) {
      return (
        <Badge variant="destructive">
          <XCircle className="h-3 w-3 mr-1" />
          Failed
        </Badge>
      );
    }
    
    if (hasData) {
      return (
        <Badge variant="default">
          <CheckCircle className="h-3 w-3 mr-1" />
          Complete
        </Badge>
      );
    }
    
    return (
      <Badge variant="outline">
        Ready
      </Badge>
    );
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FlaskConical className="h-5 w-5" />
            <CardTitle>Bioprocess Analysis</CardTitle>
          </div>
          {getStatusBadge()}
        </div>
        <CardDescription>
          {fileName ? 
            `Run comprehensive analysis for ${fileName}` :
            "Select a file to run bioprocess analysis including growth rates, yields, and peak detection"
          }
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-2">
          <h4 className="text-sm font-medium">Available Analyses:</h4>
          <ul className="text-sm text-muted-foreground space-y-1">
            <li>• Specific Growth Rate (μ) during exponential phase</li>
            <li>• Product/Substrate Yield Coefficients</li>
            <li>• Peak Detection for metabolic events</li>
            <li>• Statistical validation (R², confidence intervals)</li>
          </ul>
        </div>

        <div className="flex items-center gap-2">
          <Button 
            onClick={onRunAnalysis}
            disabled={!fileId || loading}
            size="sm"
            className="flex items-center gap-2"
          >
            {loading ? (
              <>
                <RefreshCw className="h-4 w-4 animate-spin" />
                Analyzing...
              </>
            ) : hasData ? (
              <>
                <RefreshCw className="h-4 w-4" />
                Re-run Analysis
              </>
            ) : (
              <>
                <Play className="h-4 w-4" />
                Run Analysis
              </>
            )}
          </Button>
          
          {!fileId && (
            <p className="text-sm text-muted-foreground">
              Upload a CSV file to enable analysis
            </p>
          )}
        </div>

        {error && (
          <div className="text-sm text-destructive">
            Analysis failed: {error}
          </div>
        )}
      </CardContent>
    </Card>
  );
}