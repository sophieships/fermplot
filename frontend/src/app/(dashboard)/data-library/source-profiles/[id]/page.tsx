import SourceProfileView from '@/features/source-profiles/source-profile-view';

export default async function SourceProfileRoute({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <SourceProfileView profileId={id} />;
}
