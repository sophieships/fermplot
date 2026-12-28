# Joint positivity on a unit box

For affine forms `f` and `g`, the question is whether **one** point in
`[0,1]ⁿ` makes both values strictly positive. In [Joint.lean](Joint.lean),
`Support.Joint.sound` proves the verdict of every accepted certificate
over a linearly ordered field, including in dimension zero.

- A yes certificate gives a point. The checker tests every coordinate and
  evaluates both forms there.
- A no certificate gives nonnegative weights `a,b`, at least one positive.
  The checker maximizes `a f + b g` by choosing 1 for every nonnegative
  coefficient and 0 elsewhere. A maximum of zero suffices to rule out
  simultaneous strict positivity.

`complete` proves that a certificate exists. If the maximum of `f` is
nonpositive, weights `1,0` suffice. Otherwise choose a corner maximizing
`g/f` among corners with positive `f`. When joint positivity fails, weights
`−g,f` from that corner suffice. A positive weighted maximum would improve
the ratio or yield a feasible point by mixing two corners. Only the proof
enumerates corners.

`lift_iff` shows that for rational coefficients, feasibility is unchanged
when the point can range over any ordered field. The proof casts each
numerator and denominator directly.

## Record format

[JointReplay.lean](JointReplay.lean) reads a single line with one space
between tokens. Write a nonnegative integer dimension, the two forms,
a flag and its payload, in this order.

```text
n f₀ f₁ … fₙ g₀ g₁ … gₙ flag payload
```

Each form starts with its constant, followed by coefficients in coordinate
order. Each value except `n` and the flag takes two decimal integer tokens,
a signed numerator and a positive denominator. Flag `1` takes exactly `n`
coordinates. Flag `0` takes exactly two weights, in `f,g` order.

`Support.Joint.accept` returns `true` for a valid certificate of either
kind. Rejection leaves feasibility undecided. `accept_sound` relates the
flag of the parsed record to feasibility. Matching the coefficients to
application inputs and producing the certificate remain external steps.

## Replay

The balance evaluator calls `_jointly_positive` only when both separate maxima are
positive, as the balance evaluator (`backend/app/services/balance/evaluator/`) requires.
The replay supplies positive maxima and signed coefficients for each reading.
To compare on a unit box it multiplies each coefficient by the reading's limit,
using the limit's shortest decimal representation as the contract states. It
subtracts the sum of the positive coefficients from the corresponding maximum
to recover the constant term.

For each case [replay_joint.py](replay_joint.py) enumerates corners to find a
witness. It checks the evaluator's decision and asks Lean to check the witness.
The cases include exact contact, a gap of 2⁻¹²⁰ on either side, unequal losses
for two possible moves, and very small and large limits. Each case also supplies
a false claim. A separate control treats 0.1 as the exact binary fraction, which
reverses a near-contact decision.

The proof covers the certificate for each supplied pair of forms. It excludes the
search order in the evaluator, the conversion of the limits, and the calculation
of the maxima and coefficients from a run.

Run `make -j1 check` here with the pinned toolchain and backend environment.
To check just two example records after the build, use the following command.

```sh
LEAN_NUM_THREADS=1 LEAN_PATH=.build lean -j1 --run Check.lean joint <<'RECORDS'
2 -2 1 2 1 1 1 3 1 -4 1 0 1 1 5 8 1 1
2 -2 1 2 1 1 1 2 1 -4 1 0 1 0 2 1 1 1
RECORDS
```

Both records pass. For `f = 2x + y − 2` and `g = 3 − 4x`, the first
gives `(5/8,1)`. Changing `g` to `2 − 4x` leaves both separate maxima
positive. The second record proves that `2f + g = 2y − 2 ≤ 0`.
