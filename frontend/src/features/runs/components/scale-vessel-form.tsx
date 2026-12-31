import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  scaleAPI,
  type Vessel,
  type VesselFields,
  type VesselReceipt,
} from '@/lib/api/endpoints/run-scale';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal } from '../lib/run-write';

type Props = {
  runId: string;
  initial: Vessel | null;
  close: () => void;
  assign: (id: string) => void;
};

export function ScaleVesselForm({ runId, initial, close, assign }: Props) {
  const [vessel] = useState(initial);
  const [power, setPower] = useState(String(vessel?.power_number ?? ''));
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<VesselReceipt>({
    invalidate: [
      runKeys.vessels(scopeKey),
      runKeys.scale(scopeKey, runId),
      runKeys.detail(scopeKey, runId),
    ],
    refusal: commandRefusal('A scientist can edit equipment.'),
  });
  async function save(form: FormData) {
    const value = (key: string) => String(form.get(key) ?? '').trim();
    const number = (key: string) => Number(value(key));
    const body: VesselFields = {
      name: vessel?.name ?? value('name'),
      total_volume_l: vessel?.total_volume_l ?? number('capacity'),
      impeller_type: vessel?.impeller_type ?? (value('type') as VesselFields['impeller_type']),
      baffle_count: vessel?.baffle_count ?? number('baffles'),
      sparger_type: vessel?.sparger_type ?? value('sparger'),
      max_airflow_l_min: vessel?.max_airflow_l_min,
      max_agitation_rpm: vessel?.max_agitation_rpm,
      max_head_pressure_kpa: vessel?.max_head_pressure_kpa,
      tank_diameter_m: number('tank'),
      impeller_diameter_m: number('diameter'),
      impeller_count: number('count'),
      power_number: power ? Number(power) : null,
      power_number_origin: power ? (value('origin') as VesselFields['power_number_origin']) : null,
      power_number_reference: power ? value('reference') : null,
    };
    const receipt = await command.run(
      commandSignature(vessel ? 'vessels.update' : 'vessels.create', [vessel?.id, body]),
      (key) => scaleAPI.saveVessel(vessel, body, key)
    );
    if (!receipt) return;
    close();
    if (!vessel) assign(receipt.result.id);
  }
  const select = 'block h-9 rounded-md border bg-background px-2';
  const positive = { type: 'number', step: 'any', min: Number.MIN_VALUE, required: true };
  return (
    <form
      className="space-y-3 rounded-lg border p-4"
      onSubmit={(e) => {
        e.preventDefault();
        void save(new FormData(e.currentTarget));
      }}
    >
      <h3 className="font-medium">{vessel ? 'Edit ' + vessel.name : 'New vessel'}</h3>
      <div className="flex flex-wrap items-end gap-3">
        {!vessel && (
          <>
            <label>
              Vessel name
              <Input required name="name" maxLength={255} />
            </label>
            <label>
              Total capacity (L)
              <Input name="capacity" {...positive} />
            </label>
            <label>
              Impeller type
              <select className={select} name="type" defaultValue="" required>
                <option value="" disabled>
                  Choose type
                </option>
                <option value="rushton_turbine">Rushton turbine</option>
                <option value="pitched_blade">Pitched blade</option>
                <option value="marine_propeller">Marine propeller</option>
                <option value="other">Other</option>
              </select>
            </label>
            <label>
              Baffles
              <Input required name="baffles" type="number" min={0} step={1} />
            </label>
            <label>
              Sparger type
              <Input required name="sparger" maxLength={100} />
            </label>
          </>
        )}
        <label>
          Tank diameter (m)
          <Input name="tank" {...positive} defaultValue={vessel?.tank_diameter_m} />
        </label>
        <label>
          Impeller diameter (m)
          <Input name="diameter" {...positive} defaultValue={vessel?.impeller_diameter_m} />
        </label>
        <label>
          Impellers
          <Input
            name="count"
            required
            type="number"
            min={1}
            step={1}
            defaultValue={vessel?.impeller_count}
          />
        </label>
        <label>
          Power number
          <Input
            name="power"
            {...positive}
            required={false}
            value={power}
            onChange={(e) => setPower(e.target.value)}
          />
        </label>
        {power && (
          <>
            <label>
              Source
              <select
                required
                className={select}
                name="origin"
                defaultValue={vessel?.power_number_origin ?? ''}
              >
                <option value="" disabled>
                  Choose source
                </option>
                <option value="vendor_sheet">Vendor sheet</option>
                <option value="measured">Measured</option>
                <option value="literature">Literature</option>
              </select>
            </label>
            <label>
              Power number reference
              <Input
                required
                name="reference"
                maxLength={500}
                defaultValue={vessel?.power_number_reference ?? ''}
              />
            </label>
          </>
        )}
      </div>
      {command.error && <p role="alert">{command.error}</p>}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={command.busy}>
          {vessel ? 'Update vessel for all linked runs' : 'Create and assign vessel'}
        </Button>
        <Button type="button" size="sm" variant="outline" disabled={command.busy} onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
