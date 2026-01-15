'use client';

import { useState } from 'react';
import FileUpload from '@/features/upload/components/file-upload';

export default function UploadView() {
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);

  function handleUploadComplete(success: boolean, fileName?: string): void {
    if (!success) {
      setUploadStatus(fileName ? `Upload failed for ${fileName}.` : 'Upload failed.');
      return;
    }
    if (fileName) {
      setUploadStatus(`Successfully uploaded ${fileName}.`);
    }
  }

  return (
    <div className="container mx-auto px-4 py-8">
      <main className="flex flex-col items-center">
        <FileUpload onUploadComplete={handleUploadComplete} />
        {uploadStatus && (
          <div
            className={`mt-6 p-4 rounded-md text-center w-full max-w-xl
                         ${uploadStatus.includes('Successfully') ? 'bg-green-100 text-green-700' : 'bg-red-100 text-red-700'}`}
          >
            {uploadStatus}
          </div>
        )}
      </main>
    </div>
  );
}
