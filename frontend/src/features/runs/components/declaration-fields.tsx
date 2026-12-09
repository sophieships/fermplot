import type { ComponentProps, ReactNode } from 'react';
import { z } from 'zod';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { type MetricListItem, metricsAPI } from '@/lib/api/endpoints/metrics';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';

const PAGE_LIMIT = 200;

export async function listAllMetrics(signal: AbortSignal): Promise<MetricListItem[]> {
  const metrics: MetricListItem[] = [];
  for (;;) {
    const page = await metricsAPI.list(
      { limit: PAGE_LIMIT, offset: metrics.length, include_unreviewed: true },
      { signal }
    );
    metrics.push(...page.metrics);
    if (page.metrics.length === 0 || metrics.length >= page.total) return metrics;
  }
}

export function text(value: number | undefined) {
  return value === undefined ? '' : String(value);
}

export function statedNumber(message: string) {
  return z
    .string()
    .trim()
    .min(1, message)
    .transform(Number)
    .pipe(z.number({ error: message }));
}

const fieldRefusal = z.object({ code: z.string(), field: z.string(), message: z.string() });

export function readFieldRefusal(failure: unknown, code: string) {
  if (!isAPIError(failure) || failure.status !== 422) return null;
  const detail = problemDetail(failure.body, fieldRefusal);
  return detail?.code === code ? detail : null;
}

interface FieldLabel {
  id: string;
  label: string;
  error?: string;
  required?: boolean;
}

function feedback(id: string, error?: string, description?: string) {
  return {
    id,
    'aria-invalid': error ? true : undefined,
    'aria-describedby':
      [error && `${id}-error`, description && `${id}-description`].filter(Boolean).join(' ') ||
      undefined,
  };
}

export function Field({
  id,
  label,
  error,
  required,
  description,
  children,
}: FieldLabel & {
  description?: string;
  children: (props: ReturnType<typeof feedback>) => ReactNode;
}) {
  return (
    <div className="grid min-w-0 content-start gap-2">
      <Label htmlFor={id}>
        {label}
        {required && <span aria-hidden="true">*</span>}
      </Label>
      {children(feedback(id, error, description))}
      {description && (
        <p id={`${id}-description`} className="text-sm text-muted-foreground">
          {description}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

interface SelectFieldProps extends FieldLabel {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  disabled?: boolean;
  description?: string;
  children: ReactNode;
}

export function SelectField({
  value,
  onChange,
  placeholder,
  disabled,
  children,
  ...field
}: SelectFieldProps) {
  return (
    <Field {...field}>
      {(props) => (
        <Select value={value} onValueChange={onChange} disabled={disabled}>
          <SelectTrigger {...props} className="w-full min-w-0">
            <SelectValue placeholder={placeholder} />
          </SelectTrigger>
          <SelectContent>{children}</SelectContent>
        </Select>
      )}
    </Field>
  );
}

export function MetricSelect({
  metrics,
  noneValue,
  savedMetric,
  ...field
}: Omit<SelectFieldProps, 'children'> & {
  metrics: readonly MetricListItem[];
  noneValue?: string;
  savedMetric?: { id: string; name: string } | null;
}) {
  return (
    <SelectField {...field}>
      {noneValue && <SelectItem value={noneValue}>None</SelectItem>}
      {metrics.map((metric) => (
        <SelectItem key={metric.id} value={metric.id}>
          {metric.display_name}
        </SelectItem>
      ))}
      {savedMetric?.id === field.value && !metrics.some(({ id }) => id === savedMetric.id) && (
        <SelectItem value={savedMetric.id} disabled>
          {savedMetric.name} · Inactive
        </SelectItem>
      )}
    </SelectField>
  );
}

type TextFieldProps = FieldLabel &
  Omit<ComponentProps<typeof Input>, 'onChange'> & { onChange: (value: string) => void };

export function TextField({ id, label, error, required, onChange, ...input }: TextFieldProps) {
  return (
    <Field id={id} label={label} error={error} required={required}>
      {(props) => (
        <Input
          {...input}
          {...props}
          required={required}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </Field>
  );
}

export function NumberField(props: TextFieldProps) {
  return <TextField {...props} inputMode="decimal" />;
}

export function bindFields<Draft>(
  id: string,
  draft: Draft,
  onChange: (draft: Draft) => void,
  errorAt: (field: string) => string | undefined
) {
  return <Key extends string & keyof Draft>(key: Key, label: string, error = errorAt(key)) => ({
    id: `${id}-${key}`,
    label,
    value: draft[key],
    error,
    onChange: (value: Draft[Key]) => onChange({ ...draft, [key]: value }),
  });
}
