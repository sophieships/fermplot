import { notFound } from 'next/navigation';
import BatchView from '@/features/upload-batch/batch-view';

export default async function SourceProfileBatchRoute({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const [{ id }, { revision, batch }] = await Promise.all([params, searchParams]);
  if (typeof revision !== 'string') notFound();
  const batchId = typeof batch === 'string' ? batch : null;
  return <BatchView profileId={id} revisionId={revision} batchId={batchId} />;
}
