import BoardEditorView from '@/features/boards/board-editor-view';

export default async function BoardPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <BoardEditorView boardId={id} />;
}
