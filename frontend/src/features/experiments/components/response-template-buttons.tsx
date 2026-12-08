import { Button } from '@/components/ui/button';
import type { ResponseAuthoring } from '@/lib/api/endpoints/analysis-choices';
import { namedResponseDraft, type ResponseDraft } from '../lib/response-drafts';

export function ResponseTemplateButtons({
  authoring,
  disabled,
  position,
  onAdd,
}: {
  authoring: ResponseAuthoring;
  disabled: boolean;
  position: number;
  onAdd: (draft: ResponseDraft) => void;
}) {
  return authoring.templates.map((template) => (
    <Button
      key={template.quantity}
      size="sm"
      variant="outline"
      disabled={disabled}
      onClick={() => onAdd(namedResponseDraft(template, authoring.event_tolerance, position))}
    >
      {template.label}
    </Button>
  ));
}
