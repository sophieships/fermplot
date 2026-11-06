"""Find NUL characters in decoded text and nested JSON data."""


def nul_location(value: object) -> list[str | int] | None:
    """Return the path to the first NUL in a string, key or nested value, or None.

    An empty path means the value itself is a string that contains NUL; a NUL inside an
    object key ends the path at that key.
    """
    if isinstance(value, str):
        return [] if "\x00" in value else None
    if isinstance(value, (dict, list)):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for key, item in items:
            if isinstance(key, str) and "\x00" in key:
                return [key]
            nested = nul_location(item)
            if nested is not None:
                return [key, *nested]
    return None
