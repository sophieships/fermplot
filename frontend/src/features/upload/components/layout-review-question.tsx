'use client';

import type { LayoutQuestion } from '@/lib/api/endpoints/source-files';
import {
  answerKey,
  answerSlots,
  type ElapsedSpan,
  formatSpan,
  type LayoutAnswers,
  readDate,
  slotOptions,
  UNIT_HOURS,
} from '../lib/layout-answers';

const HEADINGS: Readonly<Record<LayoutQuestion['kind'], string>> = {
  table: 'Table',
  decimal: 'Decimal separator',
  time_encoding: 'Time encoding',
  date_order: 'Date order',
  elapsed_unit: 'Elapsed time unit',
  time_column: 'Time column',
  identifier: 'Constant column',
  series: 'Series',
  shape: 'Table shape',
  unread_rows: 'Rows with no time',
};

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
  return answerSlots(question).map((column) => {
    const key = answerKey(question, column);
    const evidence = question.evidence.filter((cell) => column === null || cell.column === column);
    const span = question.kind === 'elapsed_unit' && column !== null ? spanOf(column) : null;
    return (
      <fieldset key={key} className="space-y-1.5">
        <legend className="text-sm font-medium">
          {Object.hasOwn(HEADINGS, question.kind) ? HEADINGS[question.kind] : 'Layout question'}
          {column !== null && `: ${header[column] ?? column}`}
        </legend>
        {question.kind !== 'date_order' && evidence.length > 0 && (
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
              value={option.id}
              checked={answers[key] === option.id}
              onChange={() => onAnswer(key, option.id)}
              className="accent-primary mt-1"
            />
            <span>
              {option.label}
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
