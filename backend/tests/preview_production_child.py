"""The production preview child, in a build where the responses capability is registered.

`IMPLEMENTED_CAPABILITIES` deliberately omits responses, so the product stays off until it
is registered for release, and every responses test supplies that registration itself.
A subprocess cannot inherit a monkeypatch, so this module applies the same registration
before importing the child and then runs the production entry point unchanged. It scripts
nothing: the work, the handshake, the timer and the address-space cap are the real ones.
"""

import sys

from app.core import capabilities

capabilities.IMPLEMENTED_CAPABILITIES = frozenset({"planning", "responses"})

from app.workers import preview_child  # noqa: E402


def main() -> int:
    """Run the production child with responses registered for this process."""
    return preview_child.main()


if __name__ == "__main__":
    sys.exit(main())
