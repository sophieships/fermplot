import React, { useState, useCallback } from 'react';
import { useRouter } from 'next/navigation';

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

interface FileUploadProps {
  onUploadComplete?: (success: boolean, fileName?: string) => void;
}

const FileUpload: React.FC<FileUploadProps> = ({ onUploadComplete }) => {
  const router = useRouter();
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [backendResponse, setBackendResponse] = useState<FileUploadResponse | null>(null);

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    if (event.target.files) {
      const files = Array.from(event.target.files);
      setSelectedFiles(prevFiles => [...prevFiles, ...files]);
      setUploadMessage(null);
    }
  };

  const handleDrop = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(false);
    if (event.dataTransfer.files) {
      const files = Array.from(event.dataTransfer.files);
      setSelectedFiles(prevFiles => [...prevFiles, ...files]);
      setUploadMessage(null);
    }
  }, []);

  const handleDragOver = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(true);
  }, []);

  const handleDragLeave = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(false);
  }, []);

  const handleRealUpload = async (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    
    setIsUploading(true);
    setUploadProgress(0);
    setUploadMessage(null);
    setBackendResponse(null);

    try {
      const response = await fetch(`/api/upload`, {
        method: 'POST',
        body: formData,
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Upload failed');
      }

      const data: FileUploadResponse = await response.json();
      setBackendResponse(data);
      setUploadMessage(`Successfully uploaded ${data.filename} - ${data.rows_processed} rows processed, ${data.columns_detected.length} columns detected`);
      setSelectedFiles([]);
      
      if (onUploadComplete) {
        onUploadComplete(true, data.filename);
      }

      // Navigate to analytics with file_id after a brief delay to show success message
      setTimeout(() => {
        router.push(`/analytics?file=${data.file_id}`);
      }, 2000);

    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : 'Unknown error';
      console.error('Upload error:', error);
      setUploadMessage(`Failed to upload ${file.name}: ${message}`);
      if (onUploadComplete) {
        onUploadComplete(false, file.name);
      }
    } finally {
      setIsUploading(false);
      setUploadProgress(100);
    }
  };

  const handleUpload = async () => {
    if (selectedFiles.length === 0) {
      setUploadMessage('Please select a file to upload.');
      return;
    }

    const fileToUpload = selectedFiles[0]; // Handle first file
    await handleRealUpload(fileToUpload);
  };

  const removeFile = (fileName: string) => {
    setSelectedFiles(prevFiles => prevFiles.filter(file => file.name !== fileName));
  };

  return (
    <div className="max-w-xl mx-auto p-6 bg-card shadow-lg rounded-lg border">
      <h2 className="text-2xl font-semibold text-center text-foreground mb-6">Upload Your Files</h2>

      {/* Drag and Drop Area */}
      <div
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        className={`border-2 border-dashed rounded-md p-8 text-center cursor-pointer transition-colors duration-200 ease-in-out
                    ${isDragOver 
                      ? 'border-primary bg-primary/10' 
                      : 'border-muted-foreground/30 hover:border-muted-foreground/50 bg-background'
                    }`}
      >
        <input
          type="file"
          multiple
          onChange={handleFileChange}
          className="hidden"
          id="file-browse-input"
        />
        <label htmlFor="file-browse-input" className="cursor-pointer">
          <p className="text-muted-foreground">
            {isDragOver ? "Release to drop files" : "Drag & drop files here, or click to browse"}
          </p>
          <span className="mt-2 block text-sm text-primary hover:text-primary/80">
            Browse for files
          </span>
        </label>
      </div>

      {/* Selected Files Display */}
      {selectedFiles.length > 0 && (
        <div className="mt-6">
          <h3 className="text-lg font-medium text-foreground mb-2">Selected Files:</h3>
          <ul className="space-y-2">
            {selectedFiles.map((file, index) => (
              <li key={index} className="flex justify-between items-center p-3 bg-muted rounded-md shadow-sm">
                <div>
                  <p className="text-sm font-medium text-foreground">{file.name}</p>
                  <p className="text-xs text-muted-foreground">
                    {(file.size / 1024).toFixed(2)} KB - {file.type}
                  </p>
                </div>
                <button
                  onClick={() => removeFile(file.name)}
                  className="text-destructive hover:text-destructive/80 font-semibold text-sm transition-colors"
                  aria-label={`Remove ${file.name}`}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}


      {/* Upload Button */}
      {selectedFiles.length > 0 && !isUploading && (
        <div className="mt-6 text-center">
          <button
            onClick={handleUpload}
            className="bg-primary hover:bg-primary/90 text-primary-foreground font-bold py-3 px-6 rounded-lg shadow-md
                       transition-all duration-150 ease-in-out transform hover:scale-105
                       disabled:opacity-50 disabled:cursor-not-allowed"
            disabled={isUploading || selectedFiles.length === 0}
          >
            Upload
          </button>
        </div>
      )}

      {/* Progress Bar */}
      {isUploading && (
        <div className="mt-6">
          <p className="text-sm font-medium text-foreground mb-1">Uploading...</p>
          <div className="w-full bg-muted rounded-full h-4 overflow-hidden">
            <div
              className="bg-primary h-4 rounded-full transition-all duration-300 ease-in-out"
              style={{ width: `${uploadProgress}%` }}
            ></div>
          </div>
          <p className="text-xs text-muted-foreground text-right mt-1">{uploadProgress}%</p>
        </div>
      )}

      {/* Backend Response Display */}
      {backendResponse && (
        <div className="mt-4 p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-md">
          <h4 className="text-sm font-medium text-green-800 dark:text-green-300 mb-2">
            Upload Analysis Complete
          </h4>
          <div className="space-y-2 text-xs">
            <div className="flex justify-between">
              <span className="text-green-700 dark:text-green-400">Rows Processed:</span>
              <span className="font-mono text-green-800 dark:text-green-300">{backendResponse.rows_processed}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-green-700 dark:text-green-400">Columns Detected:</span>
              <span className="font-mono text-green-800 dark:text-green-300">{backendResponse.columns_detected.length}</span>
            </div>
            <div className="mt-3">
              <span className="text-green-700 dark:text-green-400">Time Ranges:</span>
              <div className="mt-1 max-h-24 overflow-y-auto">
                {Object.entries(backendResponse.time_ranges).slice(0, 5).map(([variable, range]) => (
                  <div key={variable} className="flex justify-between text-xs">
                    <span className="text-green-600 dark:text-green-400 truncate max-w-[120px]">
                      {variable}:
                    </span>
                    <span className="font-mono text-green-700 dark:text-green-300">
                      {range[0].toFixed(1)}h - {range[1].toFixed(1)}h
                    </span>
                  </div>
                ))}
                {Object.keys(backendResponse.time_ranges).length > 5 && (
                  <div className="text-xs text-green-600 dark:text-green-400 italic">
                    ...and {Object.keys(backendResponse.time_ranges).length - 5} more variables
                  </div>
                )}
              </div>
            </div>
          </div>
          <div className="mt-3 text-xs text-green-600 dark:text-green-400">
            🚀 Redirecting to analytics in a moment...
          </div>
          {backendResponse.resolution_status && (
            <div className="mt-4 border-t border-green-200/60 pt-3 text-xs text-green-700 dark:text-green-300">
              <div className="font-medium mb-2">Metric Resolution</div>
              {backendResponse.resolution_status.auto_created.length > 0 && (
                <div className="mb-2">
                  <span className="font-medium">Auto-created:</span>{' '}
                  {backendResponse.resolution_status.auto_created.join(', ')}
                </div>
              )}
              {Object.keys(backendResponse.resolution_status.ambiguous).length > 0 && (
                <div className="mb-2">
                  <div className="font-medium">Ambiguous:</div>
                  <ul className="mt-1 space-y-1">
                    {Object.entries(backendResponse.resolution_status.ambiguous).map(
                      ([column, data]) => (
                        <li key={column}>
                          {column} → {data.selected}
                          {data.candidates.length > 1 && (
                            <span className="text-green-600 dark:text-green-400">
                              {' '}
                              (candidates: {data.candidates.join(', ')})
                            </span>
                          )}
                        </li>
                      )
                    )}
                  </ul>
                </div>
              )}
              {backendResponse.resolution_status.fallback &&
                backendResponse.resolution_status.fallback.length > 0 && (
                  <div>
                    <span className="font-medium">Fallback:</span>{' '}
                    {backendResponse.resolution_status.fallback.join(', ')}
                  </div>
                )}
            </div>
          )}
        </div>
      )}

      {/* Success/Error Messages */}
      {uploadMessage && (
        <div className={`mt-4 p-3 rounded-md text-sm text-center
                       ${uploadMessage.includes('Successfully') 
                         ? 'bg-green-100 dark:bg-green-900/20 text-green-700 dark:text-green-400' 
                         : 'bg-red-100 dark:bg-red-900/20 text-red-700 dark:text-red-400'}`}
        >
          {uploadMessage}
        </div>
      )}
    </div>
  );
};

export default FileUpload;
