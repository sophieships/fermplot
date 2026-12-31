import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { GAS_METRICS } from '@/lib/run-gas';

export function CompareGasPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger size="compact" aria-label="Off-gas series">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="none">Off-gas series</SelectItem>
        <SelectItem value="vessel_our">OUR (whole vessel)</SelectItem>
        <SelectItem value="vessel_cer">CER (whole vessel)</SelectItem>
        <SelectItem value="our">OUR (volume-normalized)</SelectItem>
        <SelectItem value="cer">CER (volume-normalized)</SelectItem>
        <SelectItem value="rq">RQ</SelectItem>
        <SelectItem value="o2_uptake_total">Cumulative O₂ uptake</SelectItem>
        <SelectItem value="co2_release_total">Cumulative CO₂ release</SelectItem>
        <SelectItem value="oxygen_transfer_capacity">
          {GAS_METRICS.oxygen_transfer_capacity}
        </SelectItem>
        <SelectItem value="kla">{GAS_METRICS.kla}</SelectItem>
      </SelectContent>
    </Select>
  );
}
