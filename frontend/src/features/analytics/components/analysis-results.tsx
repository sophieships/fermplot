"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { TrendingUp, Activity, Target, Clock, AlertCircle } from "lucide-react";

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

interface AnalysisResultsProps {
  data: AnalysisResult;
  loading?: boolean;
  error?: string | null;
}

export function AnalysisResults({ data, loading, error }: AnalysisResultsProps) {
  if (loading) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Activity className="h-5 w-5" />
            Analysis Results
          </CardTitle>
          <CardDescription>Running bioprocess analysis...</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="animate-pulse space-y-4">
            <div className="h-4 bg-muted rounded w-3/4"></div>
            <div className="h-4 bg-muted rounded w-1/2"></div>
            <div className="h-4 bg-muted rounded w-2/3"></div>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (error) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <AlertCircle className="h-5 w-5 text-destructive" />
            Analysis Error
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-2 p-3 rounded-md border border-destructive bg-destructive/10 text-destructive">
            <AlertCircle className="h-4 w-4" />
            <span className="text-sm">{error}</span>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (!data) {
    return null;
  }

  const { analyses } = data;

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Activity className="h-5 w-5" />
            Analysis Results
          </CardTitle>
          <CardDescription>
            Bioprocess analysis for {data.filename}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          {/* Growth Rate Analysis */}
          {analyses.growth_rate && (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <TrendingUp className="h-4 w-4" />
                <h3 className="font-semibold">Specific Growth Rate (μ)</h3>
              </div>
              
              {analyses.growth_rate.error || !analyses.growth_rate.growth_rate ? (
                <div className="flex items-center gap-2 p-3 rounded-md border border-muted bg-muted/50">
                  <AlertCircle className="h-4 w-4" />
                  <span className="text-sm">
                    {analyses.growth_rate.error || 'Growth rate could not be calculated'}
                  </span>
                </div>
              ) : (
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <div className="space-y-2">
                    <p className="text-sm text-muted-foreground">Growth Rate</p>
                    <div className="font-mono text-lg">
                      {analyses.growth_rate.growth_rate.toFixed(3)} h⁻¹
                    </div>
                  </div>
                  
                  <div className="space-y-2">
                    <p className="text-sm text-muted-foreground">R²</p>
                    <div className="font-mono text-lg">
                      {analyses.growth_rate.r_squared.toFixed(3)}
                      <Badge 
                        variant={analyses.growth_rate.r_squared > 0.9 ? "default" : "secondary"}
                        className="ml-2"
                      >
                        {analyses.growth_rate.r_squared > 0.9 ? "Good" : "Fair"}
                      </Badge>
                    </div>
                  </div>
                  
                  <div className="space-y-2">
                    <p className="text-sm text-muted-foreground">Doubling Time</p>
                    <div className="font-mono text-lg">
                      {analyses.growth_rate.doubling_time ? 
                        `${analyses.growth_rate.doubling_time.toFixed(2)} h` : 
                        'N/A'
                      }
                    </div>
                  </div>
                  
                  <div className="space-y-2">
                    <p className="text-sm text-muted-foreground">Exponential Phase</p>
                    <div className="font-mono text-sm">
                      {analyses.growth_rate.exponential_phase[0].toFixed(1)} - {analyses.growth_rate.exponential_phase[1].toFixed(1)} h
                    </div>
                  </div>
                </div>
              )}
              
              <p className="text-sm text-muted-foreground">
                Based on {analyses.growth_rate.variable_used}
              </p>
            </div>
          )}

          {/* Yield Analysis */}
          {analyses.yield && (
            <>
              <Separator />
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  <Target className="h-4 w-4" />
                  <h3 className="font-semibold">Yield Coefficient</h3>
                </div>
                
                {analyses.yield.error ? (
                  <div className="flex items-center gap-2 p-3 rounded-md border border-muted bg-muted/50">
                    <AlertCircle className="h-4 w-4" />
                    <span className="text-sm">{analyses.yield.error}</span>
                  </div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                    <div className="space-y-2">
                      <p className="text-sm text-muted-foreground">Yield (Y p/s)</p>
                      <div className="font-mono text-lg">
                        {analyses.yield.yield.toFixed(3)} g/g
                      </div>
                    </div>
                    
                    <div className="space-y-2">
                      <p className="text-sm text-muted-foreground">Substrate Consumed</p>
                      <div className="font-mono text-lg">
                        {analyses.yield.substrate_consumed.toFixed(2)} g/L
                      </div>
                    </div>
                    
                    <div className="space-y-2">
                      <p className="text-sm text-muted-foreground">Product Formed</p>
                      <div className="font-mono text-lg">
                        {analyses.yield.product_formed.toFixed(2)} kg
                      </div>
                    </div>
                  </div>
                )}
                
                <p className="text-sm text-muted-foreground">
                  {analyses.yield.product_variable} / {analyses.yield.substrate_variable}
                </p>
              </div>
            </>
          )}

          {/* Peak Detection */}
          {analyses.peaks && Object.keys(analyses.peaks).length > 0 && (
            <>
              <Separator />
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  <Activity className="h-4 w-4" />
                  <h3 className="font-semibold">Detected Peaks</h3>
                </div>
                
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {Object.entries(analyses.peaks).map(([variable, peakData]) => (
                    <div key={variable} className="space-y-2">
                      <p className="text-sm font-medium">{variable}</p>
                      <div className="flex items-center gap-2">
                        <Badge variant="outline">
                          {peakData.peak_times.length} peaks
                        </Badge>
                        {peakData.peak_times.length > 0 && (
                          <p className="text-sm text-muted-foreground">
                            at {peakData.peak_times.map(t => `${t.toFixed(1)}h`).join(', ')}
                          </p>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}

          {/* No Analysis Available */}
          {!analyses.growth_rate && !analyses.yield && (!analyses.peaks || Object.keys(analyses.peaks).length === 0) && (
            <div className="flex items-center gap-2 p-3 rounded-md border border-muted bg-muted/50">
              <AlertCircle className="h-4 w-4" />
              <span className="text-sm">
                No analysis could be performed. This may be due to insufficient data or missing required variables (OD 600, Product, Glucose).
              </span>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}