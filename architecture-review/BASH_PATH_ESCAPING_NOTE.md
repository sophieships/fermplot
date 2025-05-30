# Bash Path Escaping Note

When working with paths containing special characters (especially parentheses), always use quotes:

## Examples:
```bash
# WRONG - causes syntax error
cp src/app/(dashboard)/page.tsx dest/

# CORRECT - use quotes
cp 'src/app/(dashboard)/page.tsx' dest/

# Also correct - escape special characters
cp src/app/\(dashboard\)/page.tsx dest/
```

## Common special characters that need escaping:
- Parentheses: ( )
- Spaces
- Ampersands: &
- Dollar signs: $

## Best practice: Always quote paths with special characters
```bash
cp 'path/with/(special)/chars' 'destination/path'
```