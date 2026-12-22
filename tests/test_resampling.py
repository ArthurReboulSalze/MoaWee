"""How the two Python engines call the resampler, read in their code: their libraries are not needed."""
import ast
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class Resampling(unittest.TestCase):
    def test_one_thread_does_it_for_every_request(self):
        """The libsoxr of Termux ends the process when a second thread resamples (Galaxy A70, 22/12/2026)."""
        for name in ("transcription", "voix"):
            tree = ast.parse((REPO / name / "server.py").read_text(encoding="utf-8"))
            uses = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "resample"]
            given = [c.args[0] for c in ast.walk(tree) if isinstance(c, ast.Call) and c.args
                     and ast.unparse(c.func) == "RESAMPLER.submit"]
            self.assertTrue(uses, name)
            self.assertEqual({id(n) for n in uses}, {id(n) for n in given}, name)


if __name__ == "__main__":
    unittest.main()
