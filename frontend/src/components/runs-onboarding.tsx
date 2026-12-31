import { IconChartLine, IconUpload } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { switchableDemoWorkspace } from '@/lib/demo-workspace';
import { dynamic } from '@/lib/dynamic';
import { logError } from '@/lib/error-utils';
import { formatFileSize } from '@/lib/format-number';
import { toast } from '@/lib/toast';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

const ExampleRuns = dynamic(() => import('./example-runs'), {
  loading: () => <Skeleton className="h-56" />,
});

const STEPS = [
  [
    'Choose a file',
    `Use an export up to ${formatFileSize(50 * 1024 * 1024)} with units in the column headings.`,
  ],
  [
    'Check the readings',
    'Check the file type and time zone. After upload, review the columns and time range.',
  ],
  ['View the plot', 'Choose “View run” to plot the measurements on the Data tab.'],
];

function ExampleProject() {
  const { principal, isSwitching, selectWorkspace } = useCurrentUser();
  const demo = switchableDemoWorkspace(principal);
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline">
          <IconChartLine aria-hidden="true" />
          Open example project
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader reserveCloseSpace>
          <DialogTitle>Example project · Yeast fermentation</DialogTitle>
          {/* eslint-disable-next-line fermplot/no-helper-text -- Prevent mistaking simulated readings for saved lab data. */}
          <DialogDescription>
            Simulated data from two 2 L vessels. No runs are saved in your workspace.
          </DialogDescription>
        </DialogHeader>
        <ExampleRuns />
        <DialogFooter>
          {demo && (
            <Button
              variant="outline"
              disabled={isSwitching}
              onClick={() => {
                void selectWorkspace(demo.id).catch((error) => {
                  logError(error);
                  toast.error(`Could not open ${demo.name}. Try again.`);
                });
              }}
            >
              Open shared workspace
            </Button>
          )}
          <DialogClose asChild>
            <Button>Close example</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function RunsOnboarding() {
  const { principal } = useCurrentUser();
  const canUpload = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  return (
    <section
      aria-label="No runs yet"
      className="flex flex-col gap-5 rounded-xl border bg-card p-5 sm:p-6"
    >
      <h2 className="text-xl font-semibold">{canUpload ? 'Plot your first run' : 'No runs yet'}</h2>
      {canUpload ? (
        <ol className="order-last grid gap-4 lg:order-none lg:grid-cols-3 lg:gap-6">
          {STEPS.map(([title, detail], index) => (
            <li key={title} className="flex gap-3">
              <span
                aria-hidden="true"
                className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-sm font-semibold text-primary"
              >
                {index + 1}
              </span>
              <div>
                <h3 className="font-medium leading-6">{title}</h3>
                {/* eslint-disable-next-line fermplot/no-helper-text -- File limits, time zone and column checks prevent importing the wrong format. */}
                <p className="mt-1 text-sm text-muted-foreground">{detail}</p>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <p className="my-4 text-sm text-muted-foreground">
          Ask a workspace technician or scientist to upload a run.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {canUpload && (
          <Button variant="cta" asChild>
            <Link to="/upload">
              <IconUpload aria-hidden="true" />
              Upload a file
            </Link>
          </Button>
        )}
        <ExampleProject />
      </div>
    </section>
  );
}
