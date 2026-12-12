import { useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type StagedSourceFileReceipt, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { CommandError } from '../components/layout-review-approve';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

export function useExampleFile(initialId: string | null = null) {
  const id = useId();
  const [file, setFile] = useState<File | null>(null);
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });
  const stagedId = stage.receipt?.result.id ?? (file ? null : initialId);
  const stageFile = (example: File) =>
    stage.run(commandSignature('source_files.stage', fileIdentity(example)), (key) =>
      sourceFilesAPI.stage(example, key)
    );

  return {
    stagedId,
    busy: stage.busy,
    input: (label: string, disabled: boolean) => (
      <div className="w-full max-w-md space-y-2">
        <Label htmlFor={id}>{label}</Label>
        <Input
          id={id}
          type="file"
          disabled={stage.busy || disabled}
          onChange={(event) => {
            const example = event.target.files?.[0];
            if (!example) return;
            setFile(example);
            void stageFile(example);
          }}
        />
        {stage.busy && (
          <p role="status" className="text-sm text-muted-foreground">
            Staging…
          </p>
        )}
        <CommandError error={stage.error} />
        {stage.error && file && (
          <Button variant="outline" onClick={() => void stageFile(file)}>
            Stage again
          </Button>
        )}
      </div>
    ),
  };
}
