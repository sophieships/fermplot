import type { LayoutQuestion } from '@/lib/api/endpoints/source-files';
import {
  answerKey,
  answerSlots,
  asRecord,
  type ElapsedSpan,
  formatSpan,
  type LayoutAnswers,
  questionHeading,
  readDate,
  slotOptions,
  UNIT_HOURS,
} from '../lib/layout-answers';

import { SELECT_CLASS } from './upload-read-options';

type Evidence = LayoutQuestion['evidence'];

function OptionHint({
  kind,
  optionId,
  evidence,
  span,
}: {
  kind: LayoutQuestion['kind'];
  optionId: string;
  evidence: Evidence;
  span: ElapsedSpan | null;
}) {
  const hours = UNIT_HOURS.get(optionId);
  let hint: string | null = null;
  if (kind === 'date_order') {
    const read = evidence.flatMap((cell) => readDate(cell.text, optionId) ?? []);
    hint = read.length > 0 ? read.join(' · ') : null;
  } else if (kind === 'elapsed_unit' && span !== null && hours !== undefined) {
    hint = formatSpan(span.length * hours);
  }
  return hint === null ? null : (
    <span className="block font-mono text-xs text-muted-foreground">{hint}</span>
  );
}

function reviewHeading(question: LayoutQuestion) {
  if (question.options[0]?.id.startsWith('rows')) return 'Which table should be read?';
  if (question.options[0]?.id.startsWith('apply')) return 'Which column gives sensor quality?';
  if (question.options[0]?.id === 'controls') return 'Leave out blanks, standards and controls?';
  if (question.options[0]?.id === 'flag') return 'How should these quality codes be read?';
  if (question.options[0]?.id === 'zero_bad') return 'What do the quality codes mean?';
  if (question.options[0]?.id === 'omit') return 'Are these missing readings?';
  if (question.options[0]?.id === 'reject') return 'Leave out the marked rows?';
  if (question.options[0]?.id === 'process') return 'Does this clock measure process time?';
  if (question.options[0]?.id === 'unplaced') return 'No vessel named · where does this column go?';
  if (question.options[0]?.id === 'vessels') return 'Which columns belong to each vessel?';
  const fields = question.options[0]?.sets;
  if (asRecord(fields?.unread_rows)?.reading) return 'Which records hold measurements?';
  if (asRecord(fields?.blocks)?.source === 'headers') return 'What do the repeated headers mean?';
  return questionHeading(question.kind);
}

export function LayoutReviewQuestion({
  question,
  header,
  answers,
  onAnswer,
  spanOf,
}: {
  question: LayoutQuestion;
  header: readonly string[];
  answers: LayoutAnswers;
  onAnswer: (key: string, optionId: string) => void;
  spanOf: (column: number) => ElapsedSpan | null;
}) {
  if (question.kind === 'series' && question.options[0]?.id === 'split')
    return <p role="alert">{question.options[0].label}</p>;
  const heading = reviewHeading(question);
  const manySeries =
    question.kind === 'series' && !question.per_column && question.options.length > 6;
  if (
    manySeries ||
    (question.kind === 'time_column' && !question.columns.length && question.options.length > 1)
  ) {
    const options = manySeries
      ? [...question.options].sort((a, b) => Number(b.id === 'none') - Number(a.id === 'none'))
      : question.options;
    return (
      <label className="grid max-w-sm gap-2 text-sm font-medium">
        {manySeries
          ? 'Which series should be read?'
          : 'Which column holds time, starting in row 1?'}
        <select
          className={SELECT_CLASS}
          value={answers[question.id] ?? ''}
          onChange={(event) => onAnswer(question.id, event.target.value)}
        >
          <option value="" disabled>
            {manySeries ? 'Choose a series' : 'Choose a column and time unit'}
          </option>
          {options.map((option) => (
            <option
              key={option.id}
              value={option.id}
              disabled={Object.keys(option.sets).length === 0 && !option.table}
            >
              {option.label}
            </option>
          ))}
        </select>
      </label>
    );
  }
  const slots = answerSlots(question);
  return (heading === undefined && slots.length === 0 ? [null] : slots).map((column) => {
    const key = answerKey(question, column);
    const evidence = question.evidence.filter((cell) => column === null || cell.column === column);
    const span = question.kind === 'elapsed_unit' && column !== null ? spanOf(column) : null;
    return (
      <fieldset key={key} disabled={heading === undefined} className="space-y-1.5">
        <legend className="text-sm font-medium">
          {heading ?? 'Layout question'}
          {column !== null && `: ${header[column] ?? column}`}
        </legend>
        {evidence.length > 0 && (
          <p className="font-mono text-xs text-muted-foreground">
            {evidence.map((cell) => cell.text).join(' · ')}
          </p>
        )}
        {span !== null && (
          <p className="text-xs text-muted-foreground">
            Rows {span.firstRow}–{span.lastRow}
          </p>
        )}
        {slotOptions(question, column).map((option) => (
          <label key={option.id} className="flex items-start gap-2 text-sm">
            <input
              type="radio"
              name={key}
              disabled={Object.keys(option.sets).length === 0 && !option.table}
              value={option.id}
              checked={heading !== undefined && answers[key] === option.id}
              onChange={() => {
                if (heading !== undefined) onAnswer(key, option.id);
              }}
              className="accent-primary mt-1"
            />
            <span>
              {option.label}
              {Object.keys(option.sets).length === 0 && !option.table && (
                <span className="block text-xs text-muted-foreground">
                  {option.id === 'time_of_day'
                    ? 'Add the date and time zone.'
                    : 'This layout cannot read that choice.'}
                </span>
              )}
              <OptionHint
                kind={question.kind}
                optionId={option.id}
                evidence={evidence}
                span={span}
              />
            </span>
          </label>
        ))}
      </fieldset>
    );
  });
}
