"""The board vocabulary and item limit shared by requests and stored boards."""

from typing import Literal

BoardState = Literal["active", "archived"]
BoardItemBinding = Literal["current", "pinned"]
BoardItemOrigin = Literal["manual", "template", "detached"]

BOARD_ITEM_LIMIT = 24
