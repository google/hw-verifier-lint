# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Standalone AST + call-graph reachability soundness linter for hardware benchmarks."""

import argparse
import ast
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set, Tuple


def _is_cocotb_test_decorator(dec: ast.AST) -> bool:
    s = ast.unparse(dec)
    return "cocotb.test" in s or s == "test" or s.startswith("test(")


def _calls_in_node(node: ast.AST) -> Set[str]:
    names = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name):
                names.add(n.func.id)
            elif isinstance(n.func, ast.Attribute):
                names.add(n.func.attr)
    return names


def _has_assert_or_raise(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, (ast.Assert, ast.Raise)):
            return True
        if isinstance(n, ast.Call):
            s = ast.unparse(n.func)
            if any(k in s for k in ("TestFailure", "TestError", "pytest.fail", "fail(")):
                return True
    return False


def _has_log_error(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in ("error", "critical", "fatal"):
                return True
    return False


def _has_truthy_subprocess_assert(node: ast.AST) -> List[int]:
    lines = []
    for n in ast.walk(node):
        if isinstance(n, ast.Assert):
            test = n.test
            if isinstance(test, ast.Call):
                fn = ast.unparse(test.func)
                if fn.endswith("subprocess.run") or fn == "run":
                    kw_names = {kw.arg for kw in test.keywords}
                    if "check" not in kw_names:
                        lines.append(n.lineno)
    return lines


def _has_return_false(node: ast.AST) -> List[int]:
    lines = []
    for n in ast.walk(node):
        if isinstance(n, ast.Return) and isinstance(n.value, ast.Constant) and n.value.value is False:
            lines.append(n.lineno)
    return lines


def _find_invalid_regexes(tree: ast.AST) -> List[Tuple[int, str]]:
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in ("search", "match", "findall", "compile", "sub") and n.args:
                arg0 = n.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    try:
                        re.compile(arg0.value)
                    except re.error as e:
                        bad.append((n.lineno, f"{arg0.value!r} ({e})"))
    return bad


def _collect_functions_and_methods(tree: ast.AST) -> Dict[str, List[ast.AST]]:
    funcs: Dict[str, List[ast.AST]] = defaultdict(list)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[node.name].append(node)
    return funcs


def _reachable_nodes(entrypoints: List[ast.AST], all_funcs: Dict[str, List[ast.AST]]) -> List[ast.AST]:
    visited_ids: Set[int] = set()
    queue = list(entrypoints)
    out = []
    while queue:
        cur = queue.pop()
        if id(cur) in visited_ids:
            continue
        visited_ids.add(id(cur))
        out.append(cur)
        for callee in _calls_in_node(cur):
            for target in all_funcs.get(callee, []):
                if id(target) not in visited_ids:
                    queue.append(target)
    return out


def lint_python_files(files: Dict[str, str], task_id: str = "<dir>") -> List[dict]:
    """Lint a mapping of {rel_path: python_source} representing one harness/task."""
    findings = []
    all_funcs: Dict[str, List[ast.AST]] = defaultdict(list)
    cocotb_entries: List[Tuple[str, ast.AST]] = []
    pytest_entries: List[Tuple[str, ast.AST]] = []
    runner_parses_logs = False

    for path, src in files.items():
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(src, filename=path)
        except SyntaxError as e:
            findings.append({
                "task": task_id, "file": path, "line": e.lineno or 0,
                "code": "E000", "severity": "ERROR",
                "message": f"SyntaxError in harness: {e.msg}",
            })
            continue
        if "test_runner" in os.path.basename(path):
            if any(tok in src for tok in ("ERROR", "FAIL", ".log", "results.xml")):
                if "re.search" in src or "in line" in src or "ET.parse" in src:
                    runner_parses_logs = True
        for name, nodes in _collect_functions_and_methods(tree).items():
            all_funcs[name].extend(nodes)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(_is_cocotb_test_decorator(d) for d in node.decorator_list):
                    cocotb_entries.append((path, node))
                elif node.name.startswith("test_"):
                    pytest_entries.append((path, node))

        for ln, detail in _find_invalid_regexes(tree):
            findings.append({
                "task": task_id, "file": path, "line": ln,
                "code": "W001", "severity": "WARNING",
                "message": f"Invalid regex pattern: {detail}",
            })

    if cocotb_entries:
        reach = _reachable_nodes([n for _, n in cocotb_entries], all_funcs)
        if not any(_has_assert_or_raise(n) for n in reach) and not runner_parses_logs:
            any_log_err = any(_has_log_error(n) for n in reach)
            sub = "log.error-only (no assert/raise)" if any_log_err else "no assert, raise, or error log"
            p0, n0 = cocotb_entries[0]
            findings.append({
                "task": task_id, "file": p0, "line": n0.lineno,
                "code": "E001", "severity": "ERROR",
                "message": f"Reachable @cocotb.test call graph has zero assertions ({sub})",
            })

    seen_rf: Set[Tuple[str, int]] = set()
    seen_ts: Set[Tuple[str, int]] = set()
    for path, entry in pytest_entries:
        for ln in _has_return_false(entry):
            if (path, ln) not in seen_rf:
                seen_rf.add((path, ln))
                findings.append({
                    "task": task_id, "file": path, "line": ln,
                    "code": "E002", "severity": "ERROR",
                    "message": f"Pytest entrypoint {entry.name}() returns False (silently marked PASSED by pytest)",
                })
        reach = _reachable_nodes([entry], all_funcs)
        for node in reach:
            for ln in _has_truthy_subprocess_assert(node):
                key = (path, ln)
                if key not in seen_ts:
                    seen_ts.add(key)
                    findings.append({
                        "task": task_id, "file": path, "line": ln,
                        "code": "E003", "severity": "ERROR",
                        "message": "Reachable assert(subprocess.run(...)) without .returncode or check=True",
                    })

    joined = "\n".join(files.values())
    if "synth.py" in " ".join(files.keys()) or ("yosys" in joined.lower() and "PERCENT_CELLS" in joined):
        if not any(k in joined for k in ("equiv_make", "miter", "sat -seq", "formal", "lec")):
            findings.append({
                "task": task_id, "file": "<harness>", "line": 0,
                "code": "W002", "severity": "WARNING",
                "message": "PPA/synthesis harness has no equivalence or formal check",
            })

    return findings


def lint_directory(root: Path) -> List[dict]:
    files = {}
    for p in sorted(root.rglob("*.py")):
        rel = str(p.relative_to(root))
        try:
            files[rel] = p.read_text(errors="replace")
        except OSError:
            pass
    return lint_python_files(files, task_id=str(root))


def lint_cvdp_jsonl(jsonl_path: Path) -> List[dict]:
    all_findings = []
    with open(jsonl_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            tid = obj.get("id", "<unknown>")
            harness_files = obj.get("harness", {}).get("files", {})
            if harness_files:
                all_findings.extend(lint_python_files(harness_files, task_id=tid))
    return all_findings


def main():
    ap = argparse.ArgumentParser(description="Hardware Benchmark & RLVR Verifier Soundness Linter")
    ap.add_argument("target", help="Directory of Python testbenches OR CVDP-format .jsonl file")
    ap.add_argument("--json", dest="json_out", help="Write structured JSON report to path")
    ap.add_argument("--fail-on-error", action="store_true", help="Exit non-zero if any E00x error is found")
    ap.add_argument("--strict", action="store_true", help="Also exit non-zero on W00x warnings")
    args = ap.parse_args()

    target = Path(args.target)
    if target.is_dir():
        findings = lint_directory(target)
    elif target.is_file() and target.suffix == ".jsonl":
        findings = lint_cvdp_jsonl(target)
    else:
        print(f"ERROR: target must be a directory or .jsonl file: {target}", file=sys.stderr)
        sys.exit(2)

    counts = defaultdict(int)
    for item in findings:
        counts[item["code"]] += 1

    errors = [x for x in findings if x["severity"] == "ERROR"]
    warnings = [x for x in findings if x["severity"] == "WARNING"]

    print(f"hw-verifier-lint: scanned {target}")
    print(f"  Errors: {len(errors)} | Warnings: {len(warnings)} | Breakdown: {dict(sorted(counts.items()))}")
    for item in findings[:25]:
        print(f"  [{item['code']}] {item['task']} :: {item['file']}:{item['line']} - {item['message']}")
    if len(findings) > 25:
        print(f"  ... ({len(findings) - 25} more findings; use --json to inspect all)")

    if args.json_out:
        Path(args.json_out).write_text(json.dumps({
            "target": str(target),
            "summary": {"errors": len(errors), "warnings": len(warnings), "by_code": dict(sorted(counts.items()))},
            "findings": findings,
        }, indent=2))

    if args.fail_on_error and errors:
        sys.exit(1)
    if args.strict and (errors or warnings):
        sys.exit(1)


if __name__ == "__main__":
    main()
