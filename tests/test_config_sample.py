import re
import unittest
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = REPO_ROOT / "config-sample.yaml"


class ConfigSampleSafetyTests(unittest.TestCase):
    def setUp(self):
        self.raw = SAMPLE_PATH.read_text(encoding="utf-8")
        self.config = yaml.safe_load(self.raw)

    def test_sample_is_inert_by_default(self):
        self.assertEqual(self.config["appointments"], [])
        self.assertFalse(self.config["auto"])
        self.assertFalse(self.config["confirm_real_submission"])
        self.assertIsNone(self.config["bark"])
        self.assertEqual(self.config["totp_secret"], "")

    def test_sample_contains_only_obvious_identity_placeholders(self):
        self.assertEqual(self.config["username"], "REPLACE_WITH_STUDENT_ID")
        self.assertEqual(self.config["password"], "REPLACE_WITH_IAAA_PASSWORD")
        self.assertEqual(self.config["phone"], "REPLACE_WITH_STUDENT_PHONE")

        sensitive_number_patterns = (
            r"(?<!\d)1[3-9]\d{9}(?!\d)",
            r"(?<!\d)\d{17}[\dXx](?!\d)",
            r"(?<!\d)\d{10}(?!\d)",
        )
        for pattern in sensitive_number_patterns:
            self.assertIsNone(re.search(pattern, self.raw))


if __name__ == "__main__":
    unittest.main()
