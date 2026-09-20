import type { Icon } from '@tabler/icons-react';
import { IconClock } from '@tabler/icons-react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';

interface ComingSoonProps {
  title: string;
  description?: string;
  icon?: Icon;
  relatedLink?: {
    label: string;
    href: string;
  };
}

export function ComingSoon({
  title,
  description,
  icon: FeatureIcon = IconClock,
  relatedLink,
}: ComingSoonProps) {
  return (
    <div className="flex h-full min-h-[60vh] flex-col items-center justify-center gap-6 p-8 text-center">
      <div className="rounded-full bg-muted p-6">
        <FeatureIcon className="h-12 w-12 text-muted-foreground" />
      </div>

      <div className="space-y-2">
        <h2 className="text-2xl font-semibold">{title}</h2>
        {description ? <p className="text-muted-foreground max-w-md">{description}</p> : null}
      </div>

      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <IconClock className="h-4 w-4" />
        <span>Coming Soon</span>
      </div>

      {relatedLink && (
        <Button asChild variant="outline">
          <Link href={relatedLink.href}>{relatedLink.label}</Link>
        </Button>
      )}
    </div>
  );
}
