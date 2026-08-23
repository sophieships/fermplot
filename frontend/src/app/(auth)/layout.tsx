import Image from 'next/image';
import Link from 'next/link';

/**
 * Chrome for the unauthenticated surfaces: one centred column, the logo, and
 * nothing that reads a principal or a workspace. Anything workspace-aware here
 * would try to resolve context a visitor to /login does not have yet.
 */
export default function AuthLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <div className="bg-muted/40 flex min-h-svh flex-col items-center justify-center px-4 py-10">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <Link
          href="/login"
          className="flex items-center justify-center gap-2 self-center font-semibold"
        >
          <Image src="/fermplot_logo.png" width={28} height={28} alt="" className="size-7" />
          <span className="text-lg">fermPlot</span>
        </Link>
        {children}
      </div>
    </div>
  );
}
