import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ayascode_sandbox import is_safe_for_plan_mode, run_command


class TestPlanModePythonExec(unittest.TestCase):
    def assert_blocked(self, cmd):
        safe, _ = is_safe_for_plan_mode(cmd)
        self.assertFalse(safe, f"should be blocked in plan mode: {cmd!r}")

    def assert_allowed(self, cmd):
        safe, _ = is_safe_for_plan_mode(cmd)
        self.assertTrue(safe, f"should be allowed in plan mode: {cmd!r}")

    def test_python_c_blocked(self):
        for cmd in [
            'python -c "print(1)"',
            "python3 -c 'print(1)'",
            'py -c "print(1)"',
            'python.exe -c "print(1)"',
            "python -m http.server",
            "python -e exit",
            "python script.py",
            "python -c\"print(1)\"",
            "node -e \"console.log(1)\"",
            "node app.js",
            "python",
            "node",
            'dir && python -c "print(1)"',
            'python -c "print(1)" | grep 1',
        ]:
            self.assert_blocked(cmd)

    def test_python_info_flags_allowed(self):
        for cmd in [
            "python --version",
            "python -v",
            "python -V",
            "python3 --version",
            "python3 -v",
            "py --help",
            "py -h",
            "node --version",
            "node -v",
            "node --help",
        ]:
            self.assert_allowed(cmd)

    def test_git_plan_mode(self):
        self.assert_allowed("git status")
        self.assert_allowed("git log")
        self.assert_allowed("git diff")
        self.assert_blocked("git commit -m 'test'")
        self.assert_blocked("git push")

    def test_redirection_blocked(self):
        self.assert_blocked("echo hello > out.txt")
        self.assert_blocked("python --version >> out.txt")

    def test_run_command_plan_block(self):
        res = run_command('python -c "print(1)"', mode="plan")
        self.assertFalse(res["success"])
        self.assertEqual(res["exit_code"], 126)
        self.assertIn("[PLAN MODU ENGELİ]", res["stderr"])

    def test_run_command_plan_allow(self):
        res = run_command("python --version", mode="plan")
        self.assertTrue(res["success"])
        self.assertEqual(res["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()

