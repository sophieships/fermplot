# Support proof

The [Lean proofs](../verification/support/README.md) check numerical decisions that
production code makes. No other local command needs Lean.

## Local

Install [elan](https://github.com/leanprover/elan). It downloads the version in
`verification/support/lean-toolchain` on first use.

```bash
make -j1 -C verification/support proof   # while editing: compiles only what changed
make ci-support-proof                    # before pushing: the check that CI runs
```

`make ci-support-proof` refuses any other Lean version. `make ci-changed` prints a
reminder when the diff selects the proof.

## Hosted CI

The `Support proof (Lean)` job runs on pull requests and merge trains that change one of
its inputs. `SUPPORT_PROOF_INPUTS` in `scripts/ci_changed.py` lists the proof, the
toolchain and the backend dependencies. The other inputs are the application files that
a replay driver imports and the files that those import, so a new driver needs no change
to the list. Add an input to the list if a replay runs code that is further away. The
job also runs when CI selects every lane, for example on main or for a change to the gate.

`CI success` fails if a selected proof does not pass or the selection is missing.

To change the Lean version, update `lean-toolchain` and the archive digest in
`.github/actions/toolchain/action.yml` together.
