"""Write a skeleton of an export: the same layout with every value replaced.

Usage: python3 layout_skeleton.pyz FILE [FILE ...] [-o OUTPUT] [--mask-headers]
[--keep TOKEN] [--elapsed-column NAME] [--sheet NAME] [--rows N] [--seed N]

Files share time shifts and replacement labels, including one offset for numbers
under headers named by --elapsed-column.

`make layout-skeleton` builds layout_skeleton.pyz, the one file a site runs; from a
checkout, `python3 scripts/layout_skeleton EXPORT.csv` runs the same code. Header cells,
units cells, preamble keys and status words (fermPlot's missing and non-finite markers,
text repeated in a numeric column, and each `--keep TOKEN`) are kept and printed; read
that list before sharing the skeleton. The archive reads delimited exports and .xlsx
workbooks with Python 3.9 or later and nothing else installed.

A workbook skeleton contains one sheet under its original name, which is kept and
printed. `--rows` keeps N table rows below the header and every blank row.
"""

import sys

from skeleton_cli import main

sys.exit(main())
