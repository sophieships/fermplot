'use client';

import { IconBook, IconDatabase, IconExternalLink, IconKeyboard } from '@tabler/icons-react';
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

// There is no default documentation URL. The repository's docs are private, so the
// previous default 404'd for everyone outside the project, and no public location exists
// to substitute. A deployment that publishes its own documentation sets
// NEXT_PUBLIC_DOCS_URL (Next inlines it at compile time) and the link appears; otherwise
// the section is the database reference alone, which is served by this app.
//
// "Report an issue" pointed at the same private repository's issue tracker and is gone
// for the same reason -- there is no public inbox to send someone to yet.
const DATABASE_REFERENCE_URL = '/api/docs/database';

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
  const docsUrl = process.env.NEXT_PUBLIC_DOCS_URL?.trim();

  return (
    <Dialog open={isModalOpen('help')} onOpenChange={(open) => !open && closeModal('help')}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Get Help</DialogTitle>
          <DialogDescription>Getting started, shortcuts, and references.</DialogDescription>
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
            {/* The registry holds one modal at a time, so this closes help by itself. */}
            <Button variant="outline" size="sm" onClick={() => openModal('keyboardShortcuts')}>
              <IconKeyboard className="h-4 w-4" />
              Show keyboard shortcuts
            </Button>
          </div>
          <Separator />
          <div>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">Reference</h3>
            <div className="-mx-2">
              {docsUrl && (
                <HelpLink
                  href={docsUrl}
                  icon={IconBook}
                  title="Documentation"
                  description="Setup, architecture and operating guides."
                />
              )}
              <HelpLink
                href={DATABASE_REFERENCE_URL}
                icon={IconDatabase}
                title="Database reference"
                description="Generated schema reference for stored bioprocess data."
              />
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
