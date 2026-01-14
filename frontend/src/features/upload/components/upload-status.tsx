import React from 'react';
import { CheckCircle, FileText, Clock, BarChart3, Download } from 'lucide-react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";

interface AmbiguousResolution {
  selected: string;
  candidates: string[];
}

interface ResolutionStatus {
  resolved: string[];
  auto_created: string[];
  ambiguous: Record<string, AmbiguousResolution>;
  fallback?: string[];
}

interface FileUploadResponse {
  file_id: string;
  filename: string;
  status: string;
  rows_processed: number;
  columns_detected: string[];
  time_ranges: Record<string, [number, number]>;
  resolution_status?: ResolutionStatus;
}

interface UploadStatusProps {
  uploadResponse: FileUploadResponse;
  onViewData?: () => void;
  onUploadAnother?: () => void;
  onDownloadResults?: () => void;
}

export function UploadStatus({ 
  uploadResponse, 
  onViewData, 
  onUploadAnother,
  onDownloadResults 
}: UploadStatusProps) {
  const { 
    filename, 
    rows_processed, 
    columns_detected, 
    time_ranges 
  } = uploadResponse;

  const timeRangeEntries = Object.entries(time_ranges);
  const totalDuration = timeRangeEntries.length > 0 
    ? Math.max(...timeRangeEntries.map(([, range]) => range[1])) - 
      Math.min(...timeRangeEntries.map(([, range]) => range[0]))
    : 0;

  return (
    <Card className="w-full max-w-2xl mx-auto">
      <CardHeader className="text-center">
        <div className="mx-auto mb-4">
          <CheckCircle className="h-16 w-16 text-green-500" />
        </div>
        <CardTitle className="text-xl font-bold text-green-700 dark:text-green-300">
          Upload Analysis Complete!
        </CardTitle>
        <CardDescription>
          Your bioprocess data has been successfully processed and is ready for analysis
        </CardDescription>
      </CardHeader>
      
      <CardContent className="space-y-6">
        {/* File Information */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="flex items-center gap-3 p-3 bg-muted/50 rounded-lg">
            <FileText className="h-5 w-5 text-primary" />
            <div>
              <p className="text-sm font-medium">File</p>
              <p className="text-xs text-muted-foreground truncate max-w-[150px]" title={filename}>
                {filename}
              </p>
            </div>
          </div>
          
          <div className="flex items-center gap-3 p-3 bg-muted/50 rounded-lg">
            <BarChart3 className="h-5 w-5 text-primary" />
            <div>
              <p className="text-sm font-medium">Data Points</p>
              <p className="text-xs text-muted-foreground">
                {rows_processed.toLocaleString()} rows
              </p>
            </div>
          </div>
          
          <div className="flex items-center gap-3 p-3 bg-muted/50 rounded-lg">
            <Clock className="h-5 w-5 text-primary" />
            <div>
              <p className="text-sm font-medium">Duration</p>
              <p className="text-xs text-muted-foreground">
                {totalDuration.toFixed(1)}h
              </p>
            </div>
          </div>
        </div>

        {/* Variables Summary */}
        <div>
          <h4 className="text-sm font-medium mb-3">
            Variables Detected ({columns_detected.length})
          </h4>
          <div className="grid grid-cols-2 md:grid-cols-3 gap-2 max-h-32 overflow-y-auto">
            {timeRangeEntries.slice(0, 9).map(([variable, range]) => (
              <div key={variable} className="flex items-center justify-between p-2 bg-background border rounded text-xs">
                <span className="truncate max-w-[100px]" title={variable}>
                  {variable}
                </span>
                <span className="text-muted-foreground ml-2">
                  {range[1] - range[0] > 0.1 ? `${(range[1] - range[0]).toFixed(1)}h` : 'Static'}
                </span>
              </div>
            ))}
            {timeRangeEntries.length > 9 && (
              <div className="flex items-center justify-center p-2 bg-muted/30 border border-dashed rounded text-xs text-muted-foreground">
                +{timeRangeEntries.length - 9} more
              </div>
            )}
          </div>
        </div>

        {/* Key Insights */}
        <div className="p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
          <h4 className="text-sm font-medium text-blue-800 dark:text-blue-300 mb-2">
            📊 Quick Insights
          </h4>
          <div className="grid grid-cols-2 gap-4 text-xs text-blue-700 dark:text-blue-300">
            <div>
              <span className="font-medium">Sampling Frequency:</span>
              <div className="mt-1">
                {timeRangeEntries.some(([, range]) => (range[1] - range[0]) / rows_processed < 0.1) 
                  ? "🟢 High-frequency sensors detected" 
                  : "🟡 Standard frequency data"}
              </div>
            </div>
            <div>
              <span className="font-medium">Data Quality:</span>
              <div className="mt-1">
                {columns_detected.length > 10 
                  ? "🟢 Rich multi-parameter dataset" 
                  : "🟡 Basic parameter set"}
              </div>
            </div>
          </div>
        </div>

        {/* Action Buttons */}
        <div className="flex flex-col sm:flex-row gap-3 pt-4">
          <Button onClick={onViewData} className="flex-1" size="lg">
            <BarChart3 className="h-4 w-4 mr-2" />
            View Analysis
          </Button>
          <Button onClick={onUploadAnother} variant="outline" className="flex-1" size="lg">
            <FileText className="h-4 w-4 mr-2" />
            Upload Another
          </Button>
          {onDownloadResults && (
            <Button onClick={onDownloadResults} variant="outline" size="lg">
              <Download className="h-4 w-4 mr-2" />
              Export
            </Button>
          )}
        </div>

        {/* Fine Print */}
        <div className="text-center pt-4 border-t">
          <p className="text-xs text-muted-foreground">
            🚀 You&apos;ll be automatically redirected to the analysis page, or click &quot;View Analysis&quot; above
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
