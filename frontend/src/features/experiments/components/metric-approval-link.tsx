import { Link } from '@tanstack/react-router';

export function MetricApprovalLink({ code }: { code: string }) {
  return (
    <Link
      target="_blank"
      rel="noopener noreferrer"
      to="/data-library/metrics"
      search={{ metric: code }}
      className="underline"
    >
      Open {code} in Metrics
    </Link>
  );
}
