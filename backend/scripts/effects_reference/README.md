# Effects reference calculations

The fixtures use planted polynomials, seeded PCG64 normal errors, and responses
rounded to three decimal places. Each fixture records its supplied units, model
choices, truth, seed, and the generator commit and library versions.

| Module | Method |
| --- | --- |
| `designs.py` | Generates factorial corners, regular fractions, and cyclic Plackett–Burman designs. Computes numeric codes in Decimal from all supplied design levels before converting to binary64. |
| `datasets.py` | Defines the planted polynomials, run order, blocks, missing responses, and noise draws. |
| `closed_form.py` | Uses Hadamard contrasts for orthogonal designs and partial contrasts for unequal designs. Groups replicates and adjusts for blocks within groups. Computes the run-mean curvature formula and the adjusted center contrast. |
| `least_squares.py` | Fits in natural units by SVD and maps coefficients and covariance to coded units. Type II tests compare nested fits that omit the strict multiples of the tested monomial. |
| `power.py` | Solves for the detectable effect using the two symmetric noncentral t survival probabilities. Squared t and noncentral F give the independent power check. |
| `statsmodels_check.py` | Fits coded OLS models, compares explicit nested models, and obtains effect intervals from linear contrasts. |
| `__main__.py` | Writes deterministic JSON with binary64 round-trip precision. |

The alias matrix has main-effect rows and two-factor interaction columns. A separate
correlation table also records exact interaction pairs in regular fractions. Both
tables omit zeros. For screening designs, the unused Plackett–Burman columns account
for the residual sum of squares. The curvature test uses adjusted center-indicator
SS and pure-error MS. The run-mean SS is included to show the difference under unequal
replication.

From `backend/`, regenerate both sets of numbers with the optional dependency group.

```sh
uv run --locked --no-dev --group reference python -m scripts.effects_reference \
  --statsmodels --out tests/fixtures/effects_reference
```

Pass the recorded `--commit` to retain the generator commit when rerunning from a
later checkout. Omit `--statsmodels` and `--group reference` to generate the closed-form
values alone. The defaults are `--test-level 0.05 --power 0.80`. The unit tests
compare numeric results at relative tolerance 1e-9 and absolute tolerance 1e-12.
The relative tolerance for p-values is 1e-8.

## Public method references

- NIST/SEMATECH e-Handbook of Statistical Methods, sections 1.3.5.18 and 5.3.3.4–5.3.3.5, covers two-level contrasts, regular fractions, and screening alias patterns. [Yates algorithm](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35i.htm), [fractional factorial designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri334.htm), [Plackett–Burman designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri335.htm).
- Montgomery, *Design and Analysis of Experiments*, 10th edition, sections 6.8, 7.4, 8.5, and 10.8, covers center points, block confounding, aliases, and lack of fit. NIST sections 5.3.3.7 and 4.4.4.6 give the public method details for center points and lack of fit. [Montgomery contents](https://www.wiley.com/en-us/Design-and-Analysis-of-Experiments-10th-Edition-p-9781119722106), [center points](https://www.itl.nist.gov/div898/handbook/pri/section3/pri337.htm), [lack of fit](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm).
- Plackett and Burman (1946), *The Design of Optimum Multifactorial Experiments*, describes the cyclic sign construction. [Original paper](https://studylib.net/doc/29028756/the-design-of-optimum-multifactorial-experiments---plackett).
- The SciPy noncentral t and noncentral F definitions establish the squared-statistic identity for two-sided power. [Noncentral t](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.nct.html), [noncentral F](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ncf.html).
