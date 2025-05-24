"use client"; // Required for useState and event handlers

import FileUpload from '../components/FileUpload'; // Adjusted path
import { useState } from 'react';

export default function UploadPage() {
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
      <header className="text-center mb-10">
        <h1 className="text-4xl font-bold text-gray-800">File Upload Service</h1>
        <p className="text-lg text-gray-600 mt-2">
          Easily upload your documents and images using our secure platform.
        </p>
      </header>
      
      <main className="flex flex-col items-center">
        <FileUpload onUploadComplete={handleUploadComplete} />
        {uploadStatus && (
          <div className={`mt-6 p-4 rounded-md text-center w-full max-w-xl
                         ${uploadStatus.includes('Successfully') ? 'bg-green-100 text-green-700' : 'bg-red-100 text-red-700'}`}
          >
            {uploadStatus}
          </div>
        )}
      </main>

      <footer className="text-center mt-12 text-gray-500 text-sm">
        <p>&copy; {new Date().getFullYear()} Your Company. All rights reserved.</p>
        <p>Secure and Reliable File Transfers</p>
      </footer>
    </div>
  );
}