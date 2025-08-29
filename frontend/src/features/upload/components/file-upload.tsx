import React, { useState, useCallback } from 'react';

interface FileUploadProps {
  onUploadComplete?: (success: boolean, fileName?: string) => void;
}

const FileUpload: React.FC<FileUploadProps> = ({ onUploadComplete }) => {
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);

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

  const handleUpload = async () => {
    if (selectedFiles.length === 0) {
      setUploadMessage('Please select a file to upload.');
      return;
    }

    setIsUploading(true);
    setUploadProgress(0);
    setUploadMessage(null);

    // Simulate upload process
    const fileToUpload = selectedFiles[0]; // For simplicity, upload one file at a time or handle multiple
    let progress = 0;
    const interval = setInterval(() => {
      progress += 10;
      if (progress <= 100) {
        setUploadProgress(progress);
      } else {
        clearInterval(interval);
        setIsUploading(false);
        // Simulate success/failure
        const success = Math.random() > 0.3; // 70% chance of success
        if (success) {
          setUploadMessage(`Successfully uploaded ${fileToUpload.name}`);
          setSelectedFiles([]); // Clear selection on successful upload
        } else {
          setUploadMessage(`Failed to upload ${fileToUpload.name}. Please try again.`);
        }
        if (onUploadComplete) {
          onUploadComplete(success, fileToUpload.name);
        }
      }
    }, 200);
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
