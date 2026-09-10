"""HTTP cache policy shared by private mutable reads and commands."""

NO_STORE = {"Cache-Control": "private, no-store"}
