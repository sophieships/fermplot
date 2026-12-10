import { IconTrash } from '@tabler/icons-react';
import { type KeyboardEvent, useState } from 'react';
import { z } from 'zod';
import { Button } from '@/components/ui/button';
import { SelectItem } from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type DeclaredSolution, runSolutionsAPI } from '@/lib/api/endpoints/run-solutions';
import { runKeys } from '@/lib/run-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { commandRefusal, SOLUTIONS_DENIED } from '../lib/run-write';
import {
  bindFields,
  NumberField,
  readFieldRefusal,
  SelectField,
  statedNumber,
} from './declaration-fields';

const UNITS = ['g', 'kg', 'mL', 'L'] as const;
const empty = { time_hours: '', amount: '', unit: '' };
const declaration = z.object({
  time_hours: statedNumber('Enter an elapsed hour.'),
  amount: statedNumber('Enter an amount.').pipe(
    z.number().positive("An addition's amount must be above 0.")
  ),
  unit: z.enum(UNITS, { error: 'Choose a unit.' }),
});

function preventSolutionSubmit(event: KeyboardEvent<HTMLInputElement>) {
  if (event.key === 'Enter' && !event.nativeEvent.isComposing) event.preventDefault();
}

export function SolutionAdditions({
  runId,
  solution: { id: solutionId, additions },
  onBusyChange,
}: {
  runId: string;
  solution: Pick<DeclaredSolution, 'id' | 'additions'>;
  onBusyChange: (busy: boolean) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [draft, setDraft] = useState(empty);
  const [error, setError] = useState<{ field: string; message: string } | null>(null);
  const command = useReceiptCommand({
    invalidate: [runKeys.solutions(scopeKey, runId), runKeys.detail(scopeKey, runId)],
    refusal: (failure) => {
      const detail = readFieldRefusal(failure, 'addition_invalid');
      if (!detail) return commandRefusal(SOLUTIONS_DENIED)(failure);
      setError(detail);
      return { error: '' };
    },
  });
  const field = bindFields('addition', draft, update, (key) =>
    error?.field === key ? error.message : undefined
  );
  const run: typeof command.run = async (signature, send) => {
    onBusyChange(true);
    try {
      return await command.run(signature, send);
    } finally {
      onBusyChange(false);
    }
  };

  function update(next: typeof draft) {
    setDraft(next);
    setError(null);
  }

  async function add() {
    const parsed = declaration.safeParse(draft);
    if (!parsed.success) {
      const [issue] = parsed.error.issues;
      setError({ field: String(issue.path[0]), message: issue.message });
      return;
    }
    setError(null);
    const body = parsed.data;
    const receipt = await run(
      commandSignature('run.solution.addition.add', [runId, solutionId, body]),
      (key) => runSolutionsAPI.addAddition(runId, solutionId, body, key)
    );
    if (receipt) setDraft(empty);
  }

  function remove(additionId: string) {
    setError(null);
    return run(
      commandSignature('run.solution.addition.remove', [runId, solutionId, additionId]),
      (key) => runSolutionsAPI.removeAddition(runId, solutionId, additionId, key)
    );
  }

  return (
    <section className="grid min-w-0 gap-3" aria-labelledby="solution-additions">
      <h3 id="solution-additions" className="text-sm font-medium">
        Stated additions
      </h3>
      {command.error && (
        <p role="alert" className="text-sm text-destructive">
          {command.error}
        </p>
      )}
      <fieldset className="grid min-w-0 gap-3" disabled={command.busy}>
        {additions.length > 0 && (
          <Table aria-labelledby="solution-additions">
            <TableHeader>
              <TableRow>
                <TableHead>Elapsed h</TableHead>
                <TableHead>Amount</TableHead>
                <TableHead>Unit</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead>Added by</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {additions.map(({ id, time_hours, amount, unit, kind, actor_name }) => (
                <TableRow key={id}>
                  <TableCell>{time_hours}</TableCell>
                  <TableCell>{amount}</TableCell>
                  <TableCell>{unit}</TableCell>
                  <TableCell>{kind === 'initial_charge' ? 'Initial charge' : 'Addition'}</TableCell>
                  <TableCell>{actor_name}</TableCell>
                  <TableCell className="text-right">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="max-sm:w-8"
                      aria-label={`Remove ${amount} ${unit} at ${time_hours} h`}
                      onClick={() => void remove(id)}
                    >
                      <IconTrash aria-hidden="true" className="sm:hidden" />
                      <span className="max-sm:hidden">Remove</span>
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
          <NumberField {...field('time_hours', 'Elapsed h')} onKeyDown={preventSolutionSubmit} />
          <NumberField {...field('amount', 'Amount')} onKeyDown={preventSolutionSubmit} />
          <SelectField
            {...field('unit', 'Unit')}
            placeholder="Choose a unit"
            disabled={command.busy}
          >
            {UNITS.map((unit) => (
              <SelectItem key={unit} value={unit}>
                {unit}
              </SelectItem>
            ))}
          </SelectField>
          <Button
            type="button"
            variant="outline"
            className="mt-6 justify-self-start"
            onClick={() => void add()}
          >
            Add addition
          </Button>
        </div>
      </fieldset>
    </section>
  );
}
