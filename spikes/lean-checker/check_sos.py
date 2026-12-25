"""Compare the full box checker with and without an algebraic support certificate."""

import subprocess
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory

from produce import propose

HERE = Path(__file__).resolve().parent


def points(text):
    return [tuple(map(F, row.split())) for row in text.split(",")]


def moved(rows, shift):
    return [tuple(a + b for a, b in zip(p, shift)) for p in rows]


# Twelve points of the unit sphere without a center of symmetry, and the center itself. The indicator
# of the center run is 1 - |u|^2, so h has value 1 and no slope there, but h keeps its cubic terms.
SPHERE = points("1 0 0, 0 -1 0, 0 0 1, 1/3 2/3 2/3, 2/3 -1/3 2/3, 2/3 2/3 -1/3, -2/3 -2/3 1/3, "
                "-3/5 0 -4/5, 0 4/5 -3/5, -3/5 4/5 0, -1/3 -2/3 -2/3, -2/3 1/3 2/3, 0 0 0")
PEAK = (F(1,5), F(-1,10), F(1,20))
CUBIC = moved(SPHERE, PEAK)
CUBIC_BOX = [(F(1,10), F(2,5)), (F(-3,10), F(0)), (F(-1,20), F(1,10))]
def rotated():
    # A rational rotation preserves the peak but loses diagonal dominance.
    pairs = points("3/4 3/4 0, 3/4 -3/4 0, 1 0 1, 1 0 -1, 0 1 1, 0 1 -1")
    return [((4*x-3*z)*s/5, y*s, (3*x+4*z)*s/5) for x,y,z in pairs for s in (-1,1)] + points("0 0 0")


def problem(design, box):
    rows = [(*p, F(i*i % 5)) for i, p in enumerate(design)]
    levels = " ".join(str(x) for row in rows for x in row)
    bounds = " ".join(str(x) for side in box for x in side)
    raw = f"box-v1 r1 unit {len(rows)} one-new {len(rows)-10} A coded B coded C coded {bounds} upper 1000 1 1 {levels}"
    proof = propose(rows, box, "upper", F(1000), (F(1), F(1)), budget=0)
    return raw, proof


def run(directory, name, raw, proof, expected):
    left, right = directory / "problem", directory / "proof"
    left.write_text(raw)
    right.write_text(raw + "\n" + proof)
    result = subprocess.run([HERE / ".build/box", left, right], capture_output=True, text=True)
    label = result.stdout.strip()
    if (label, result.returncode) != (expected, {"accept":0,"reject":1,"incomplete":3,"unsupported":4}[expected]):
        raise AssertionError((name, expected, label, result.returncode, result.stderr))
    print(f"{name}: {label}")


def check(directory):
    for name, design, box, anchor in [
        ("rotated", rotated(), [(-F(1,200), F(1,200))]*3, (0,0,0)),
        ("wide rotated", rotated(), [(-F(1,5), F(1,5))]*3, (0,0,0)),
        ("shifted cubic", CUBIC, CUBIC_BOX, PEAK),
    ]:
        raw, proof = problem(design, box)
        model, _, terms = proof.partition("cover sos ")
        run(directory, name, raw, proof, "accept")
        a,b,c = anchor
        octants = f"split A {a}" + f" split B {b} split C {c} leaf leaf split C {c} leaf leaf"*2
        run(directory, name+" unsplit", raw, model+"cover leaf", "incomplete")
        run(directory, name+" octants", raw, model+"cover "+octants, "incomplete")
        items = terms.split()
        items[2] = str(-F(items[2]))
        run(directory, name+" negative weight", raw, model+"cover sos "+" ".join(items), "incomplete")
        run(directory, name+" missing field", raw, proof.rsplit(" ",1)[0], "reject")
        run(directory, name+" negative margin", raw.replace("upper 1000", "upper -1000"), proof, "incomplete")
    wide = [(-F(1,20), F(7,10)), (-F(3,5), F(3,20)), (-F(1,5), F(7,40))]
    larger, _ = problem(CUBIC, wide)
    run(directory, "changed box", larger, proof, "incomplete")
    run(directory, "corner witness", larger, model+"point 7/10 -3/5 -1/5", "unsupported")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
