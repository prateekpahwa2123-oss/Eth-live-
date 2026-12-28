import unittest

from monitor.debate import review_specialists


class DebateTests(unittest.TestCase):
    def test_conflicting_independent_reports_are_not_averaged_away(self):
        result = review_specialists([
            {"agent": "Technical analysis", "status": "PARTIAL", "score": 0.8},
            {"agent": "Futures & leverage", "status": "PARTIAL", "score": -0.7},
        ])
        self.assertEqual(result["report"]["status"], "CONFLICT")
        self.assertEqual(len(result["challenges"]), 1)
        self.assertIn("UNRESOLVED", result["challenges"][0]["resolution"])

    def test_options_reports_do_not_count_as_independent_review(self):
        result = review_specialists([
            {"agent": "Options positioning", "status": "PARTIAL", "score": 1.0},
            {"agent": "Trade flow", "status": "PARTIAL", "score": 1.0},
        ])
        self.assertEqual(result["report"]["status"], "PENDING")


if __name__ == "__main__":
    unittest.main()
