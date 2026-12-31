import { useState } from 'react';
import { ChangeReasonField } from '@/components/change-reason-field';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import {
  type ChangeReason,
  toRequiredChangeReasonPayload,
  validateChangeReason,
} from '@/lib/change-reason';
import { getApiErrorMessage } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
import { useOrganisms } from '../hooks/use-organisms';
import { useRunCommand } from '../hooks/use-run-command';
import { ORGANISM_DENIED } from '../lib/run-write';

// Radix Select refuses an empty value; an organism code starts with a letter, so this names none.
const NO_ORGANISM = '__none__';

interface OrganismChoice {
  code: string;
  scientific_name: string;
}

interface RunOrganismDialogProps {
  run: RunDetail;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function RunOrganismDialog({ run, open, onOpenChange }: RunOrganismDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Organism</DialogTitle>
          <DialogDescription className="sr-only">
            Set the organism and strain of this run.
          </DialogDescription>
        </DialogHeader>
        <RunOrganismForm run={run} onClose={() => onOpenChange(false)} />
      </DialogContent>
    </Dialog>
  );
}

function organismChoices(active: readonly OrganismChoice[], current: OrganismChoice | null) {
  if (!current || active.some((organism) => organism.code === current.code)) return active;
  return [...active, current].sort((a, b) => a.scientific_name.localeCompare(b.scientific_name));
}

function RunOrganismForm({ run, onClose }: { run: RunDetail; onClose: () => void }) {
  const command = useRunCommand(run.id, ORGANISM_DENIED);
  const organisms = useOrganisms();
  const [code, setCode] = useState(run.organism?.code ?? NO_ORGANISM);
  const [strain, setStrain] = useState(run.strain ?? '');
  const [reason, setReason] = useState<ChangeReason | null>(null);
  const [note, setNote] = useState('');
  const [reasonError, setReasonError] = useState<string | null>(null);
  const none = code === NO_ORGANISM;
  const choices = organismChoices(organisms.data ?? [], run.organism ?? null);

  function save() {
    const value = { change_reason: reason, change_reason_note: note };
    const validation = validateChangeReason(value, { required: true });
    const payload = toRequiredChangeReasonPayload(value);
    if (validation || !payload) {
      setReasonError(validation);
      return;
    }
    setReasonError(null);
    command
      .update({
        organism_code: none ? null : code,
        strain: none ? null : strain.trim() || null,
        ...payload,
      })
      .then((receipt) => {
        if (receipt) onClose();
      })
      .catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
  }

  return (
    <>
      <div className="grid gap-4">
        <div className="grid gap-2">
          <Label htmlFor="run-organism-code">Organism</Label>
          <Select value={code} onValueChange={setCode}>
            <SelectTrigger id="run-organism-code" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={NO_ORGANISM}>None</SelectItem>
              {choices.map((organism) => (
                <SelectItem key={organism.code} value={organism.code}>
                  <i>{organism.scientific_name}</i>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {organisms.error ? (
            <LoadError error={organisms.error} onRetry={() => void organisms.refetch()} />
          ) : null}
        </div>
        <div className="grid gap-2">
          <Label htmlFor="run-organism-strain">Strain</Label>
          <Input
            id="run-organism-strain"
            value={strain}
            maxLength={200}
            disabled={none}
            onChange={(event) => setStrain(event.target.value)}
          />
        </div>
        <ChangeReasonField
          idPrefix="run-organism-reason"
          required
          disabled={command.busy}
          reason={reason}
          note={note}
          error={reasonError}
          onReasonChange={(next) => {
            setReason(next);
            if (reasonError) setReasonError(null);
          }}
          onNoteChange={(next) => {
            setNote(next);
            if (reasonError) setReasonError(null);
          }}
        />
        {command.error && <p className="text-sm text-destructive">{command.error}</p>}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={command.busy}>
          Cancel
        </Button>
        <Button onClick={save} disabled={command.busy}>
          Save
        </Button>
      </DialogFooter>
    </>
  );
}
