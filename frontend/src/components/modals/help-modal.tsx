import { IconClock, IconHelp } from '@tabler/icons-react';
import { DialogHeader, DialogTitle } from '@/components/ui/dialog';

export function HelpModal() {
  return (
    <>
      <DialogHeader>
        <DialogTitle>Get Help</DialogTitle>
      </DialogHeader>
      <div className="flex flex-col items-center justify-center gap-4 py-8 text-center">
        <div className="rounded-full bg-muted p-4">
          <IconHelp className="h-8 w-8 text-muted-foreground" />
        </div>
        <div className="space-y-1">
          <p className="text-muted-foreground">Documentation and help resources are coming soon.</p>
        </div>
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <IconClock className="h-4 w-4" />
          <span>Coming Soon</span>
        </div>
      </div>
    </>
  );
}
