# T4c. Control arm

Question: is Rust better than modern C++ here? Adds no new risk: it measures the alternative.

## Do

- The same covariance kernel behind the same C ABI, written in modern C++ (C++17, as the
  repository requires), with the same spec, oracle and tests.
- Measure both arms with the same gates: speed per cell (`x bench`), size, build time, lines of
  code, defects found by gates and by review.

## Gate

Both arms pass the T4a and T4b gates; the comparison is in `dev/gates/results/T4c.json`.
The result is provisional and feeds gate G.

## Kill or branch

None here; the decision is gate G.
