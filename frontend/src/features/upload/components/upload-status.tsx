import { BarChart3, CheckCircle, Clock, Download, FileText } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import type { FileUploadResponse } from '../types/upload.types';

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
  onDownloadResults,
}: UploadStatusProps): React.ReactElement {
  const { filename, rows_processed, columns_detected, time_ranges } = uploadResponse;
  const timeRangeEntries = Object.entries(time_ranges);

  const totalDuration =
    timeRangeEntries.length > 0
      ? Math.max(...timeRangeEntries.map(([, range]) => range[1])) -
        Math.min(...timeRangeEntries.map(([, range]) => range[0]))
      : 0;

  const hasHighFrequencySensors = timeRangeEntries.some(
    ([, range]) => (range[1] - range[0]) / rows_processed < 0.1
  );
  const hasRichDataset = columns_detected.length > 10;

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
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <StatCard icon={FileText} label="File" value={filename} truncate />
          <StatCard
            icon={BarChart3}
            label="Data Points"
            value={`${rows_processed.toLocaleString()} rows`}
          />
          <StatCard icon={Clock} label="Duration" value={`${totalDuration.toFixed(1)}h`} />
        </div>

        <div>
          <h4 className="text-sm font-medium mb-3">
            Variables Detected ({columns_detected.length})
          </h4>
          <div className="grid grid-cols-2 md:grid-cols-3 gap-2 max-h-32 overflow-y-auto">
            {timeRangeEntries.slice(0, 9).map(([variable, range]) => {
              const duration = range[1] - range[0];
              const displayValue = duration > 0.1 ? `${duration.toFixed(1)}h` : 'Static';
              return (
                <div
                  key={variable}
                  className="flex items-center justify-between p-2 bg-background border rounded text-xs"
                >
                  <span className="truncate max-w-[100px]" title={variable}>
                    {variable}
                  </span>
                  <span className="text-muted-foreground ml-2">{displayValue}</span>
                </div>
              );
            })}
            {timeRangeEntries.length > 9 && (
              <div className="flex items-center justify-center p-2 bg-muted/30 border border-dashed rounded text-xs text-muted-foreground">
                +{timeRangeEntries.length - 9} more
              </div>
            )}
          </div>
        </div>

        <div className="p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
          <h4 className="text-sm font-medium text-blue-800 dark:text-blue-300 mb-2">
            Quick Insights
          </h4>
          <div className="grid grid-cols-2 gap-4 text-xs text-blue-700 dark:text-blue-300">
            <div>
              <span className="font-medium">Sampling Frequency:</span>
              <div className="mt-1">
                {hasHighFrequencySensors
                  ? 'High-frequency sensors detected'
                  : 'Standard frequency data'}
              </div>
            </div>
            <div>
              <span className="font-medium">Data Quality:</span>
              <div className="mt-1">
                {hasRichDataset ? 'Rich multi-parameter dataset' : 'Basic parameter set'}
              </div>
            </div>
          </div>
        </div>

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

        <div className="text-center pt-4 border-t">
          <p className="text-xs text-muted-foreground">
            You&apos;ll be automatically redirected to the analysis page, or click &quot;View
            Analysis&quot; above
          </p>
        </div>
      </CardContent>
    </Card>
  );
}

interface StatCardProps {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string;
  truncate?: boolean;
}

function StatCard({ icon: Icon, label, value, truncate }: StatCardProps): React.ReactElement {
  return (
    <div className="flex items-center gap-3 p-3 bg-muted/50 rounded-lg">
      <Icon className="h-5 w-5 text-primary" />
      <div>
        <p className="text-sm font-medium">{label}</p>
        <p
          className={`text-xs text-muted-foreground ${truncate ? 'truncate max-w-[150px]' : ''}`}
          title={truncate ? value : undefined}
        >
          {value}
        </p>
      </div>
    </div>
  );
}
