# Demo specification

Status: draft

## Properties

### P1. Holds
Statement: It holds.
Assumptions: Finite input.
Evidence: [check](check.py)
Run: `python -c pass dev/formal/demo/check.py`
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

