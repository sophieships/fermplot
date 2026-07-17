export interface AmbiguousResolution {
  selected: string;
  candidates: string[];
}

export interface ResolutionStatus {
  resolved: string[];
  auto_created: string[];
  ambiguous: Record<string, AmbiguousResolution>;
  fallback: string[];
  unresolved?: string[];
}

export interface FileUploadResponse {
  file_id: string;
  run_id: string;
  filename: string;
  status: string;
  rows_processed: number;
  columns_detected: string[];
  time_ranges: Record<string, [number, number]>;
  resolution_status?: ResolutionStatus;
  skipped_measurements?: string[];
  warnings?: string[];
}
