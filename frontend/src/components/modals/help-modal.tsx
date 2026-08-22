'use client';

import {
  IconBook,
  IconBug,
  IconDatabase,
  IconExternalLink,
  IconKeyboard,
} from '@tabler/icons-react';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Separator } from '@/components/ui/separator';
import { ONBOARDING_STEPS } from '@/lib/onboarding';

// The docs live in the repository, which is private, so this default only resolves
// for collaborators. Deployments that publish their own documentation set
// NEXT_PUBLIC_DOCS_URL, which Next reads when the frontend is compiled.
const DEFAULT_DOCS_URL =
  'https://github.com/sophieships/fermplot-redesign/blob/main/docs/README.md';
const DATABASE_REFERENCE_URL = '/api/docs/database';
const ISSUES_URL = 'https://github.com/sophieships/fermplot-redesign/issues';

interface HelpLinkProps {
  href: string;
  icon: typeof IconBook;
  title: string;
  description: string;
}

function HelpLink({ href, icon: Icon, title, description }: HelpLinkProps): React.ReactElement {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="flex items-start gap-3 rounded-md p-2 hover:bg-accent hover:text-accent-foreground"
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="flex-1">
        <span className="flex items-center gap-1 text-sm font-medium">
          {title}
          <IconExternalLink className="h-3 w-3 text-muted-foreground" />
        </span>
        <span className="block text-xs text-muted-foreground">{description}</span>
      </span>
    </a>
  );
}

export function HelpModal() {
  const { isModalOpen, closeModal, openModal } = useKeyboardShortcuts();
  const docsUrl = process.env.NEXT_PUBLIC_DOCS_URL || DEFAULT_DOCS_URL;

  function showKeyboardShortcuts(): void {
    // The registry holds any number of modals open at once and openModal only adds,
    // so help has to be closed explicitly or it stays mounted under the shortcut list.
    closeModal('help');
    openModal('keyboardShortcuts');
  }

  return (
    <Dialog open={isModalOpen('help')} onOpenChange={(open) => !open && closeModal('help')}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Get Help</DialogTitle>
          <DialogDescription>
            Getting started, references and where to report bugs.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">Getting started</h3>
            <ol className="space-y-2">
              {ONBOARDING_STEPS.map((step, index) => (
                <li key={step} className="flex items-start gap-3">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-medium text-muted-foreground">
                    {index + 1}
                  </span>
                  <span className="text-sm">{step}</span>
                </li>
              ))}
            </ol>
          </div>
          <Separator />
          <div>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">Keyboard shortcuts</h3>
            <Button variant="outline" size="sm" onClick={showKeyboardShortcuts}>
              <IconKeyboard className="h-4 w-4" />
              Show keyboard shortcuts
            </Button>
          </div>
          <Separator />
          <div>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">Reference</h3>
            <div className="-mx-2">
              <HelpLink
                href={docsUrl}
                icon={IconBook}
                title="Documentation"
                description="Setup, architecture and operating guides."
              />
              <HelpLink
                href={DATABASE_REFERENCE_URL}
                icon={IconDatabase}
                title="Database reference"
                description="Generated schema reference for stored bioprocess data."
              />
              <HelpLink
                href={ISSUES_URL}
                icon={IconBug}
                title="Report an issue"
                description="Tell us what went wrong so it can be fixed."
              />
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
