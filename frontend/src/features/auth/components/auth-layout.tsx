import { Link } from '@tanstack/react-router';
import { FermplotMark } from '@/components/brand/fermplot-mark';
import { privacyNoticeUrl } from '@/lib/auth-mode';

export function AuthLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const privacyUrl = privacyNoticeUrl();
  return (
    <div className="bg-muted/40 flex min-h-svh flex-col items-center justify-center px-4 py-10">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <Link
          reloadDocument
          to="/login"
          className="flex items-center justify-center gap-2 self-center font-semibold"
        >
          <FermplotMark className="size-7" />
          <span className="text-lg">fermPlot</span>
        </Link>
        {children}
        {privacyUrl && (
          <a
            href={privacyUrl}
            className="text-muted-foreground hover:text-foreground self-center text-sm underline-offset-4 hover:underline"
          >
            Privacy
          </a>
        )}
      </div>
    </div>
  );
}
