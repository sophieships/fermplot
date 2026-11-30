export function deniesFraming(policy: string | undefined): boolean {
  for (const directive of policy?.split(';') ?? []) {
    const [name, ...sources] = directive.split(/[ \t\n\f\r]+/).filter(Boolean);
    if (name?.toLowerCase() === 'frame-ancestors') {
      return sources.length === 1 && sources[0] === "'none'";
    }
  }
  return false;
}
