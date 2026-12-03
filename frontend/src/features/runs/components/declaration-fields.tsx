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

export function MetricSelect({
  id,
  label,
  value,
  metrics,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  metrics: readonly MetricListItem[];
  onChange: (value: string) => void;
}) {
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {metrics.map((metric) => (
            <SelectItem key={metric.id} value={metric.id}>
              {metric.display_name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

export function NumberField({
  id,
  label,
  value,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        inputMode="decimal"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}
