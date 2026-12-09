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
"""Unit tests for hw_verifier_lint and cvdp_patcher."""

import unittest
from hw_verifier_lint.cvdp_patcher import patch_python_source
from hw_verifier_lint.linter import lint_python_files


class TestHwVerifierLint(unittest.TestCase):
    def test_catches_zero_assert_cocotb(self):
        files = {"test_dut.py": "import cocotb\n@cocotb.test()\nasync def t(dut):\n    cocotb.log.error('bad')\n"}
        self.assertIn("E001", {r["code"] for r in lint_python_files(files, "t1")})

    def test_accepts_class_method_assert_cocotb(self):
        files = {
            "test_dut.py": (
                "import cocotb\nclass C:\n    def chk(self, x): assert x == 1\n"
                "@cocotb.test()\nasync def t(dut): C().chk(1)\n"
            )
        }
        self.assertNotIn("E001", {r["code"] for r in lint_python_files(files, "t2")})

    def test_catches_and_patches_return_false(self):
        src = "def test_yosys():\n    error_after = True\n    if error_after:\n        return False\n"
        self.assertIn("E002", {r["code"] for r in lint_python_files({"synth.py": src}, "t3")})
        patched, counts = patch_python_source(src, "synth.py")
        self.assertEqual(counts["return_false"], 1)
        self.assertNotIn("E002", {r["code"] for r in lint_python_files({"synth.py": patched}, "t3")})

    def test_catches_and_patches_truthy_subprocess_run(self):
        src = "import subprocess\ndef test_sim():\n    assert(subprocess.run('echo hi', shell=True))\n"
        self.assertIn("E003", {r["code"] for r in lint_python_files({"test_sim.py": src}, "t4")})
        patched, counts = patch_python_source(src, "test_sim.py")
        self.assertEqual(counts["truthy_subproc"], 1)
        self.assertNotIn("E003", {r["code"] for r in lint_python_files({"test_sim.py": patched}, "t4")})

    def test_ignores_dead_helper_subprocess_run(self):
        files = {
            "harness_library.py": "import subprocess\ndef unused(): assert(subprocess.run('x', shell=True))\n",
            "test_runner.py": "def test_ok(): assert True\n",
        }
        self.assertNotIn("E003", {r["code"] for r in lint_python_files(files, "t5")})

    def test_catches_and_patches_invalid_regex(self):
        src = "import re\ndef check_log(s): return re.search(r'*E', s)\n"
        self.assertIn("W001", {r["code"] for r in lint_python_files({"check.py": src}, "t6")})
        patched, counts = patch_python_source(src, "check.py")
        self.assertEqual(counts["broken_regex"], 1)
        self.assertNotIn("W001", {r["code"] for r in lint_python_files({"check.py": patched}, "t6")})


if __name__ == "__main__":
    unittest.main()
