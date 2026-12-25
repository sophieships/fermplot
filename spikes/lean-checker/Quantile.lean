import Bounds

namespace Spike.Linear

private def bracket (k : Rat) : Option Interval :=
  some ⟨k / 100000000000000000, (k + 1) / 100000000000000000⟩

/-- One-sided 95% Student t. StudentTable proves each interval for the normalized density. -/
def quantile (df : Nat) : Option Interval :=
  match df with
  | 1 => bracket 631375151467504309
  | 2 => bracket 291998558035372568
  | 3 => bracket 235336343480182387
  | 4 => bracket 213184678632665031
  | 5 => bracket 201504837333302423
  | 6 => bracket 194318028051530320
  | 7 => bracket 189457860509000738
  | 8 => bracket 185954803753089839
  | 9 => bracket 183311293265623716
  | 10 => bracket 181246112281167641
  | 11 => bracket 179588481870404410
  | 12 => bracket 178228755564932007
  | 13 => bracket 177093339598687292
  | 14 => bracket 176131013577489209
  | 15 => bracket 175305035569257350
  | 16 => bracket 174588367627624992
  | 17 => bracket 173960672607507303
  | 18 => bracket 173406360661753875
  | 19 => bracket 172913281152136952
  | 20 => bracket 172471824292078727
  | _ => none

end Spike.Linear
