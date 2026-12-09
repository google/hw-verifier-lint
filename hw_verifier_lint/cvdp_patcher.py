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
"""Automated, ast.parse()-verified harness patcher for CVDP-format JSONL splits."""

import argparse
import ast
import json
import re
from pathlib import Path
from typing import Dict, Tuple

SUBPROC_RE = re.compile(r"assert\s*\(\s*(subprocess\.run\([^;\n]+?\))\s*\)")
RET_FALSE_RE = re.compile(r"if\s+error_after\s*:\s*\n(\s*)return\s+False\b")
BAD_REGEX_RE = re.compile(r"""re\.search\(\s*r(['"])\*E\1""")


def patch_python_source(src: str, filename: str = "<mem>") -> Tuple[str, Dict[str, int]]:
    """Apply safe, syntax-verified harness patches to a single Python file."""
    counts = {"truthy_subproc": 0, "return_false": 0, "broken_regex": 0}
    out = src

    def _sub_subproc(m):
        inner = m.group(1)
        if ".returncode" in inner or "check=" in inner:
            return m.group(0)
        counts["truthy_subproc"] += 1
        return f"assert ({inner}).returncode == 0"

    out = SUBPROC_RE.sub(_sub_subproc, out)

    def _sub_ret_false(m):
        indent = m.group(1)
        counts["return_false"] += 1
        return f"if error_after:\n{indent}assert not error_after, 'Synthesis error detected'"

    if "synth.py" in filename:
        out = RET_FALSE_RE.sub(_sub_ret_false, out)

    out, n_re = BAD_REGEX_RE.subn(r"re.search(r'\*E'", out)
    counts["broken_regex"] += n_re

    if any(counts.values()):
        ast.parse(out, filename=filename)  # Guarantee 0 introduced SyntaxErrors
    return out, counts


def patch_jsonl(in_path: Path, out_path: Path) -> Dict[str, int]:
    totals = {"tasks": 0, "patched_tasks": 0, "truthy_subproc": 0, "return_false": 0, "broken_regex": 0}
    out_lines = []
    with open(in_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            totals["tasks"] += 1
            files = obj.get("harness", {}).get("files", {})
            modified = False
            for fname, content in list(files.items()):
                if not fname.endswith(".py"):
                    continue
                nv, c = patch_python_source(content, filename=fname)
                if any(c.values()):
                    files[fname] = nv
                    modified = True
                    for k, v in c.items():
                        totals[k] += v
            if modified:
                totals["patched_tasks"] += 1
            out_lines.append(json.dumps(obj))
    out_path.write_text("\n".join(out_lines) + "\n")
    return totals


def main():
    ap = argparse.ArgumentParser(description="Syntax-verified CVDP harness patcher")
    ap.add_argument("input_jsonl", help="Input CVDP-format JSONL file")
    ap.add_argument("output_jsonl", help="Output patched JSONL file")
    args = ap.parse_args()
    summary = patch_jsonl(Path(args.input_jsonl), Path(args.output_jsonl))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
