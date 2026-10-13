'use client';

export function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      <p className="text-destructive mb-4">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="text-primary underline underline-offset-4 hover:text-primary/80"
      >
        Retry
      </button>
    </div>
  );
}
