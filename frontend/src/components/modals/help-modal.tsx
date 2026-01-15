import { DialogHeader, DialogTitle } from '@/components/ui/dialog';

export function HelpModal() {
  return (
    <>
      <DialogHeader>
        <DialogTitle>Get Help</DialogTitle>
      </DialogHeader>
      <div>
        {/* Modal content will go here */}
        <p>Help information will be displayed here.</p>
      </div>
    </>
  );
}
