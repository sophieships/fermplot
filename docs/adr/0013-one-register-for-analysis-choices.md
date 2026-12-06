# ADR-0013: Analysis choices share one register in code

## Problem

fermPlot makes analysis choices in several places. For example, response definitions
choose which readings count, and the Effects read chooses the reference level.
A scientist needs to know which choices can change a result and why fermPlot supplies
a particular default.

## Decision

Keep one register in code for analysis choices. The API reads it directly.
Tests check its links to the scientific specification, response definitions, and the
rules that each choice cites.

Rule: `docs/contracts/analysis-choices.md`, "Kinds and levels" and "Default rules and evidence".

## Rejected options

- **Keep a list in documentation.** Screens and tests would still need a machine-readable
  definition. Each change would require updating two lists.
- **Let each feature publish its own list.** A reader would need to find every feature
  to see all the choices that affect a result.

## What would show it wrong

A typical analysis change needs another catalog entry outside the register to explain
its choices to a scientist.

## Cost to reverse

A replacement must move each choice, its rule evidence, and the API consumers to the
new source. Scientific calculations can keep their own implementation.
