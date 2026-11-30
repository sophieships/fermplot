import { FermplotMark } from '@/components/brand/fermplot-mark';
import { Link } from '@/lib/navigation';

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
          <FermplotMark className="size-7" />
          <span className="text-lg">fermPlot</span>
        </Link>
        {children}
      </div>
    </div>
  );
}
