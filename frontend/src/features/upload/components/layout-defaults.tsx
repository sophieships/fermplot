import type { LayoutProposal } from '@/lib/api/endpoints/source-files';
import type { LayoutAnswers } from '../lib/layout-answers';
import { SELECT_CLASS } from './upload-read-options';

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
      {proposal.defaults.map(({ id, kind, columns, options, evidence }) => (
        <label key={id} className="grid items-center gap-2 sm:grid-cols-[minmax(0,1fr)_16rem]">
          <span className="max-h-24 overflow-auto break-words">
            {kind === 'time_column'
              ? 'Time column'
              : kind === 'decimal'
                ? `Decimal separator · ${evidence[0]?.text}`
                : columns
                    .map((p) => `${header[p]}: ${evidence.find((cell) => cell.column === p)?.text}`)
                    .join(' · ')}
          </span>
          <select
            className={SELECT_CLASS}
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
