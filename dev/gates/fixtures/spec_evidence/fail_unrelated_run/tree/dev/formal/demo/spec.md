# Demo specification

Status: draft

## Properties

### P1. Holds
Statement: It holds.
Assumptions: Finite input.
Evidence: [evidence](evidence.txt)
Run: `python other/run.py`
Tier: fast

### P2. Holds
Statement: It holds.
Assumptions: Finite input.
Evidence: pending T4a: oracle
Tier: fast

### P3. Holds
Statement: It holds.
Assumptions: Finite input.
Evidence: [BUILD](../../../pkg/BUILD)
Run: `bazel test //pkg:tests`
Tier: slow

