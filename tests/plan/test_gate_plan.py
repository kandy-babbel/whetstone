"""The tool gate as the planner ships it: what it shares with the planner's scripts stays the same."""
import unittest

import paths  # noqa: F401  (puts the planner's scripts on the path)
import drive
import freeze
import gate
import spec_folder


class Shared(unittest.TestCase):
    def test_the_feature_and_the_sign_are_the_planners_own(self):
        self.assertEqual(gate.FEATURE.pattern, spec_folder.FEATURE.pattern)
        self.assertEqual(gate.SIGN, freeze.SIGN)
        self.assertEqual(gate.SIGN, drive.SIGN)

    def test_the_gate_runs_from_the_planners_own_folder(self):
        self.assertEqual(drive.GATE[3], str(gate.EXT / "scripts" / "gate.py"))


if __name__ == "__main__":
    unittest.main()
