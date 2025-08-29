import { DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Separator } from "@/components/ui/separator"
import { ThemeToggle } from "@/components/theme-toggle"

export function SettingsModal() {
  return (
    <>
      <DialogHeader>
        <DialogTitle>Settings</DialogTitle>
      </DialogHeader>
      <div className="space-y-6">
        <div>
          <h3 className="text-lg font-medium">Appearance</h3>
          <p className="text-sm text-muted-foreground">
            Customize the appearance of the application.
          </p>
        </div>
        <Separator />
        <ThemeToggle />
        
        <Separator />
        
        <div>
          <h3 className="text-lg font-medium">Other Settings</h3>
          <p className="text-sm text-muted-foreground">
            Additional settings will be available here in the future.
          </p>
        </div>
      </div>
    </>
  )
} 