import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { type StagedSourceFile, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { readStoredJson, signedInStorageKey } from '@/lib/storage';

export function LastDrop({ scopeKey }: { scopeKey: string }) {
  const [ids] = useState(() => {
    const stored = readStoredJson(signedInStorageKey(scopeKey, 'last-drop'));
    return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === 'string') : [];
  });
  const query = useQuery({
    queryKey: ['last-drop', scopeKey, ids],
    enabled: ids.length > 0,
    queryFn: async ({ signal }) => {
      const remaining = new Set(ids);
      const files: StagedSourceFile[] = [];
      let cursor: string | null = null;
      do {
        const page = await sourceFilesAPI.list(
          { limit: 100, ...(cursor ? { cursor } : {}) },
          { signal }
        );
        for (const file of page.items) if (remaining.delete(file.id)) files.push(file);
        cursor = page.next_cursor;
      } while (cursor && remaining.size);
      return files;
    },
  });
  if (query.error) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (!query.data?.length) return null;
  return (
    <details className="mt-3 text-sm" open>
      <summary>Still staged from the last drop ({query.data.length})</summary>
      <ul>
        {query.data.map((file) => (
          <li key={file.id}>{file.original_name}</li>
        ))}
      </ul>
    </details>
  );
}
