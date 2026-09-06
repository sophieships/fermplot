import { Suspense } from 'react';
import ScreeningImportView from '@/features/screening/screening-import-view';

export default async function ScreeningImportPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return (
    <Suspense fallback={null}>
      <ScreeningImportView experimentId={id} />
    </Suspense>
  );
}
