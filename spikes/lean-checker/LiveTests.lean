import Live

open Spike.Linear Spike.Linear.Live

-- Adjacent doubles around ±1 have different spacings on the two sides.
#guard nearest64 (1 - 1/2^54) 1
#guard !nearest64 (1 - 1/2^53) 1
#guard nearest64 (1 + 1/2^53) 1
#guard !nearest64 (1 + 1/2^53) (1 + 1/2^52)
#guard nearest64 (1 + 3/2^53) (1 + 2/2^52)
#guard nearest64 (-1 + 1/2^54) (-1)
#guard !nearest64 (-1 + 1/2^53) (-1)
#guard nearest64 (-1 - 1/2^53) (-1)
#guard nearest64 (1/2^1075) 0
#guard !nearest64 (1/2^1075) (1/2^1074)
#guard nearest64 (3/2^1075) (1/2^1073)
#guard nearest64 (2^1024 - 2^971) (2^1024 - 2^971)
#guard !nearest64 (2^1024 - 2^970) (2^1024 - 2^971)
#guard !nearest64 (2^1024) (2^1024)
#guard !nearest64 (1/3) (1/3)
#guard nearest64 (1/3) (6004799503160661/2^54)
#guard !nearest64 (1/3) (6004799503160662/2^54)
#guard !sameCell (2001/2000) 1 (1/1000)

-- The exact sum is halfway between two doubles. It rounds to 1 before division.
#guard reportedMean ((1 + 1/2^53)/3) 3 (6004799503160661/2^54)
#guard !reportedMean ((1 + 1/2^53)/3) 3 (6004799503160662/2^54)
#guard reportedMean ((-1 - 1/2^53)/3) 3 (-6004799503160661/2^54)
#guard !reportedMean 0 0 0
#guard reportedMean (1/3) 1 (6004799503160661/2^54)
#guard reportedMean (-1/3) 1 (-6004799503160661/2^54)
#guard !reportedMean (1/3) 1 (6004799503160662/2^54)
#guard reportedMean (1/2^1075) 1 0
#guard !reportedMean (2^1024 - 2^970) 1 (2^1024 - 2^971)

#guard sameCell (10 - 1/2^49) 10 (1/100)
#guard sameCell (10 + 1/2^49) 10 (1/100)
#guard sameCell (10 + 1/250) 10 (1/100)
#guard !sameCell (10 - 1/250) 10 (1/100)
#guard !sameCell (10 - 1/2000) 10 (1/100)
#guard !sameCell (10 + 1/200) 10 (1/100)
#guard !sameCell 10 10 (1/1000)
#guard sameCell 999999 1000000 1000

private def row (id : String) (g : Option String) (a value : Rat) : Run :=
  ⟨id,id,g,⟨a,0,0⟩,value⟩

#guard ((aggregate [row "b" (some "a") 0 2, row "a" none 0 10, row "c" (some "a") 0 6]).map
    (fun bs => bs.map fun b => (b.id, b.mean))) = some [("a", 10), ("b", 4)]
#guard (aggregate [row "a" (some "g") 0 2, row "b" (some "g") 1 6]).isNone

private def sampleSource : String :=
  "experiment-v2 exact-training-maximum example signal units 2 19/20 full_quadratic raw max:v1 one-new upper 11 A 1 0 1/10 B 1 0 1/10 C 1 0 1/10 15 r00 home completed treatment factorial u00 independent -1 -1 0 27/4 r01 home completed treatment factorial u01 independent -1 0 -1 27/4 r02 home completed treatment factorial u02 independent -1 0 1 27/4 r03 home completed treatment factorial u03 independent -1 1 0 27/4 r04 home completed treatment factorial u04 independent 0 -1 -1 31/4 r05 home completed treatment factorial u05 independent 0 -1 1 31/4 r06 home completed treatment factorial u06 independent 0 1 -1 31/4 r07 home completed treatment factorial u07 independent 0 1 1 31/4 r08 home completed treatment factorial u08 independent 1 -1 0 35/4 r09 home completed treatment factorial u09 independent 1 0 -1 35/4 r10 home completed treatment factorial u10 independent 1 0 1 35/4 r11 home completed treatment factorial u11 independent 1 1 0 35/4 r12 home completed treatment factorial u12 independent 0 0 0 77/8 r13 home completed treatment factorial u13 independent 0 0 0 39/4 r14 home completed treatment factorial u14 independent 0 0 0 79/8"

private def sampleReceipt : String :=
  "example signal units 5 A 0 0 1 0 B 0 0 1 0 C 0 0 1 0 u00 -1 -1 0 1 r00 -1 -1 0 27/4 u01 -1 0 -1 1 r01 -1 0 -1 27/4 u02 -1 0 1 1 r02 -1 0 1 27/4 u03 -1 1 0 1 r03 -1 1 0 27/4 u04 0 -1 -1 1 r04 0 -1 -1 31/4 u05 0 -1 1 1 r05 0 -1 1 31/4 u06 0 1 -1 1 r06 0 1 -1 31/4 u07 0 1 1 1 r07 0 1 1 31/4 u08 1 -1 0 1 r08 1 -1 0 35/4 u09 1 0 -1 1 r09 1 0 -1 35/4 u10 1 0 1 1 r10 1 0 1 35/4 u11 1 1 0 1 r11 1 1 0 35/4 u12 0 0 0 1 r12 0 0 0 77/8 u13 0 0 0 1 r13 0 0 0 39/4 u14 0 0 0 1 r14 0 0 0 79/8"

private def sampleProof := sampleSource ++
  " 48 16 0 0 0 0 0 0 -8 -8 -8 0 6 0 0 0 0 0 0 0 0 0 0 6 0 0 0 0 0 0 0 0 0 0 6 0 0 0 0 0 0 0 0 0 0 12 0 0 0 0 0 0 0 0 0 0 12 0 0 0 0 0 0 0 0 0 0 12 0 0 0 -8 0 0 0 0 0 0 13 1 1 -8 0 0 0 0 0 0 1 13 1 -8 0 0 0 0 0 0 1 1 13 39/4 1 0 0 0 0 0 -1 -1 -1 1/160 3/4\ncover leaf"

#guard verdict sampleSource (sampleReceipt ++ " pass pass 0 1 39/4 39/4 1/1000") sampleProof =
  ("verified", 0)
#guard verdict sampleSource (sampleReceipt ++ " pass budget_exhausted 128 1 39/4 39/4 1/1000") sampleProof =
  ("fallback", 4)
#guard verdict sampleSource (sampleReceipt ++ " pass pass 0 1 39/4 49/5 1/1000") sampleProof =
  ("withheld mismatch", 2)
