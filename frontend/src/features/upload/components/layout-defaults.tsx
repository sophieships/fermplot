import type { LayoutProposal } from '@/lib/api/endpoints/source-files';
import type { LayoutAnswers } from '../lib/layout-answers';

export function LayoutDefaults({
  proposal,
  header,
  answers,
  onAnswer,
}: {
  proposal: LayoutProposal;
  header: readonly string[];
  answers: LayoutAnswers;
  onAnswer: (key: string, optionId: string) => void;
}) {
  if (!proposal.defaults?.length) return null;
  return (
    <fieldset className="space-y-2 text-sm">
      <legend className="font-medium">Import choices</legend>
      {proposal.defaults.map(({ id, columns, options, evidence }) => (
        <label key={id} className="flex flex-wrap items-center gap-2">
          <span className="break-all">
            {header[columns[0]]}: {evidence[0]?.text}
          </span>
          <select
            className="rounded-md border bg-background px-2 py-1"
            value={answers[id] ?? options[0].id}
            onChange={(event) => onAnswer(id, event.target.value)}
          >
            {options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      ))}
    </fieldset>
  );
}
