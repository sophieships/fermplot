# Species balance glossary

**Species**:
What a balance counts, such as glucose, ethanol, ammonium, carbon dioxide or biomass.
A metric that reports an amount can name the species it measures.

**Ingredient**:
What a lab weighs out, such as ammonium sulfate. One mole of ammonium sulfate gives two
moles of ammonium. The main closure ratio counts an unassayed ingredient as used up only
when `used_by_cells` is `yes`. A separate ratio also counts the known contributions of
ingredients with `no` or `not_known` as used up. For example, yeast extract with unknown
use adds its carbon only to the second ratio's input.

**Composition**:
A formula with its charge. Only an empirical formula can include an ash fraction.
A molecular formula uses whole counts and `·`, `*` or `.` between parts, such as the water
of a hydrate.
An empirical formula uses decimal counts per carbon mole. Without a formula, a composition
can give **element fractions**, such as grams of carbon or nitrogen per gram of ingredient.
The **ash fraction** is the share of dry mass the formula does not describe.

**Degree of reduction**:
The moles of electrons one mole gives up during oxidation to CO2, H2O, NH3,
phosphate and sulfate. The expression is `4C + H - 2O - 3N + 5P + 6S - charge`.
K, Na, Mg, Ca and Cl contribute by their fixed valence. A run that uses nitrate
as its nitrogen source needs another reference. Element fractions and formulas
with other elements such as iron have no degree of reduction here.

**Solution**:
A liquid that a lab makes for a run, such as batch medium, feed, base or inoculum.
A solution lists components in the lab's units, such as 500 g/L glucose or
28 % w/w ammonia. A line can name another solution.

**Addition**:
An amount of a solution that enters the vessel at a stated time. Examples include
the batch medium, the inoculum and a bolus.

**Calibration**:
The conversion from optical density to dry cell weight for one lab and one instrument.

**Species balance**:
An account of one species over an interval of a run. Its terms are the amounts at
the start and end and the amounts delivered, withdrawn or removed. Feed, additions
and oxygen uptake contribute to delivery. Sampling contributes to withdrawal.
Carbon dioxide in the off-gas contributes to removal.

**Closure**:
What stayed in the vessel and what left it, divided by what went in. For carbon, nitrogen
or electrons, each species contributes its share of that quantity. Electron closure adds
four moles of electrons to the output for each mole of signed net oxygen uptake.
Net oxygen release makes this term negative.
A result near one means the totals agree for the terms counted.

**Broth**:
The liquid and cells in a vessel, excluding gas.

**Liquid**:
The cell-free part of the broth, such as the supernatant of a centrifuged sample.

**Liquid fraction**:
The liters of liquid in one liter of broth. It is above zero and at most one.
Multiply a concentration per liter of liquid by this fraction to get the
concentration per liter of broth.

**Working volume**:
The volume of broth in a vessel. A series names its source, such as a probe, a
broth mass divided by density, a controller calculation or a record of additions
and withdrawals.
_Avoid_: level, fill volume

**Gas hold-up**:
The share of an aerated volume that is gas. Gas raises the level above that of
the broth alone.
