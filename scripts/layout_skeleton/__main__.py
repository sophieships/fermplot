"""Write a skeleton of a delimited export: the same layout with every value replaced.

Usage: python3 layout_skeleton.pyz EXPORT.csv [-o OUTPUT] [--mask-headers] [--seed N]

`make layout-skeleton` builds layout_skeleton.pyz, the one file a site runs; from a
checkout, `python3 scripts/layout_skeleton EXPORT.csv` runs the same code. Header cells,
units cells and preamble keys are kept and printed; read that list before sharing the
skeleton. Needs Python 3.9 or later and nothing else.
"""

import sys

from skeleton_cli import main

sys.exit(main())
