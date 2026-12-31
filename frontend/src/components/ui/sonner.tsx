import type { ToasterProps } from 'sonner';
import { useTheme } from '@/components/theme-provider';
import { useSonner } from '@/lib/toast';

function Toaster({ ...props }: ToasterProps): React.ReactElement | null {
  const { theme } = useTheme();
  const sonner = useSonner();
  if (!sonner) return null;

  return (
    <sonner.Toaster
      theme={theme}
      className="toaster group"
      style={{
        '--normal-bg': 'var(--popover)',
        '--normal-text': 'var(--popover-foreground)',
        '--normal-border': 'var(--border)',
      }}
      {...props}
    />
  );
}

export { Toaster };
