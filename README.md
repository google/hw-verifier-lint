# `hw-verifier-lint`

A zero-dependency Python 3 AST and call-graph reachability linter (plus automated benchmark harness patcher) for hardware LLM benchmarks and RLVR verification environments (`cocotb`, `pytest`, Yosys, Icarus Verilog, Verilator).

## What It Catches

| Code | Severity | Defect Class |
| :--- | :---: | :--- |
| `E001` | ERROR | Reachable `@cocotb.test` call graph (including `ast.ClassDef` methods) has zero `assert`/`raise` statements and the runner does not parse logs. |
| `E002` | ERROR | Reachable `pytest` `test_*()` function returns `False` on error (`pytest` marks `return False` as `PASSED`). |
| `E003` | ERROR | Reachable `assert(subprocess.run(...))` without `.returncode` or `check=True` (always truthy in Python). |
| `W001` | WARNING | Invalid regex pattern (e.g., `r'*E'`) in log-checking helpers. |
| `W002` | WARNING | Synthesis / PPA harness missing an equivalence or formal verification gate. |

## Quick Start

Requires only Python 3.10+ (standard library only, zero external dependencies).

```bash
# Lint a directory of Python hardware testbenches (non-zero exit on errors)
python3 -m hw_verifier_lint.linter /path/to/harness_dir --fail-on-error

# Lint a CVDP-format JSONL benchmark split and save a JSON report
python3 -m hw_verifier_lint.linter dataset.jsonl --json report.json --fail-on-error

# Run unit tests
python3 -m unittest discover -s tests -v
```

## License

Apache License 2.0. See `LICENSE` for details.

## Disclaimer

This is not an officially supported Google product.
