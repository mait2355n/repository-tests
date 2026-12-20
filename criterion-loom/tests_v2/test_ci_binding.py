"""Exercise the job checks without network access or a GitHub runner."""

import unittest

from check_ci import check_revisions, check_versions

PRODUCT = "a" * 40
TESTS = "b" * 40
CALLER = f"""
jobs:
  verify:
    uses: mait2355n/repository-tests/.github/workflows/criterion-loom.yml@{TESTS}
    with:
      suite_ref: "{TESTS}"
"""


class JobIdentityTests(unittest.TestCase):
    def test_runtime_versions_use_whole_components(self):
        check_versions("3.12", (3, 12), "0.10.10", "uv 0.10.10 (build details)")
        with self.assertRaisesRegex(ValueError, "Python"):
            check_versions("3.12", (3, 11), "0.10.10", "uv 0.10.10")
        with self.assertRaisesRegex(ValueError, "uv"):
            check_versions("3.12", (3, 12), "0.10.10", "uv 0.10.100")

    def test_both_pins_and_both_checkouts_must_match(self):
        check_revisions(CALLER, TESTS, PRODUCT, PRODUCT)
        with self.assertRaisesRegex(ValueError, "Product checkout"):
            check_revisions(CALLER, TESTS, "c" * 40, PRODUCT)
        for changed in (
            CALLER.replace("@" + TESTS, "@main"),
            CALLER.replace("@" + TESTS, "@" + TESTS + "f"),
            CALLER.replace("@" + TESTS, "@" + PRODUCT),
            CALLER.replace(f'"{TESTS}"', f'"{PRODUCT}"'),
            CALLER.replace("mait2355n/", "other/"),
            CALLER.replace(TESTS, PRODUCT),
        ):
            with (
                self.subTest(workflow=changed),
                self.assertRaisesRegex(ValueError, "same commit"),
            ):
                check_revisions(changed, TESTS, PRODUCT, PRODUCT)
