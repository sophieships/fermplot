'use client';

import { useState } from 'react';
import FileUpload from '@/features/upload/components/file-upload';

export default function UploadView() {
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);

  const handleUploadComplete = (success: boolean, fileName?: string) => {
    console.log('Upload complete callback in parent:');
    console.log('Success:', success);
    console.log('File Name:', fileName);
    if (success && fileName) {
      setUploadStatus(`Successfully uploaded ${fileName}.`);
    } else if (!success && fileName) {
      setUploadStatus(`Upload failed for ${fileName}.`);
    } else if (!success) {
      setUploadStatus('Upload failed.');
    }
  };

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
