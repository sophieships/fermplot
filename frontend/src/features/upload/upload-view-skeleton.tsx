export default function UploadViewSkeleton() {
  return (
    <div className="container mx-auto px-4 py-8">
      <main className="flex flex-col items-center">
        {/* File Upload Skeleton */}
        <div className="w-full max-w-xl">
          {/* Upload area skeleton */}
          <div className="border-2 border-dashed border-gray-300 rounded-lg p-8 text-center animate-pulse">
            <div className="flex flex-col items-center space-y-4">
              {/* Icon placeholder */}
              <div className="w-12 h-12 bg-gray-200 rounded-full"></div>
              
              {/* Text placeholders */}
              <div className="space-y-2">
                <div className="h-4 bg-gray-200 rounded w-48"></div>
                <div className="h-3 bg-gray-200 rounded w-32"></div>
              </div>
              
              {/* Button placeholder */}
              <div className="h-10 bg-gray-200 rounded w-32"></div>
            </div>
          </div>
          
          {/* Progress bar skeleton (optional) */}
          <div className="mt-4">
            <div className="h-2 bg-gray-200 rounded-full animate-pulse"></div>
          </div>
        </div>
        
        {/* Status message skeleton */}
        <div className="mt-6 p-4 rounded-md w-full max-w-xl animate-pulse">
          <div className="h-4 bg-gray-200 rounded w-3/4 mx-auto"></div>
        </div>
      </main>
    </div>
  );
}
