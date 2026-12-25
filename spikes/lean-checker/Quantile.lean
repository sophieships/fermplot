import Bounds

namespace Spike.Linear

private def bracket (k : Rat) : Option Interval :=
  some ⟨k / 1000000000000, (k + 1) / 1000000000000⟩

/-- One-sided 95% Student t. The CDF check is external to Lean (check_quantiles.py). -/
def quantile (df : Nat) : Option Interval :=
  match df with
  | 1 => bracket 6313751514675
  | 2 => bracket 2919985580353
  | 3 => bracket 2353363434801
  | 4 => bracket 2131846786326
  | 5 => bracket 2015048373333
  | 6 => bracket 1943180280515
  | 7 => bracket 1894578605090
  | 8 => bracket 1859548037530
  | 9 => bracket 1833112932656
  | 10 => bracket 1812461122811
  | 11 => bracket 1795884818704
  | 12 => bracket 1782287555649
  | 13 => bracket 1770933395986
  | 14 => bracket 1761310135774
  | 15 => bracket 1753050355692
  | 16 => bracket 1745883676276
  | 17 => bracket 1739606726075
  | 18 => bracket 1734063606617
  | 19 => bracket 1729132811521
  | 20 => bracket 1724718242920
  | _ => none

end Spike.Linear
