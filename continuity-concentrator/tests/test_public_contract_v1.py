from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator, FormatChecker

from continuity_concentrator.paths import schema_path
from continuity_concentrator.service import invoke


class PublicContractTests(unittest.TestCase):
    def test_public_bundle_and_errors_validate_and_reject_broken_contracts(self):
        result_schema = json.loads(schema_path("continuity-result-v1.schema.json").read_text())
        bundle_schema = json.loads(schema_path("continuity-bundle-v1.schema.json").read_text())
        for schema in (result_schema, bundle_schema):
            Draft202012Validator.check_schema(schema)
        result_validator = Draft202012Validator(result_schema)
        bundle_validator = Draft202012Validator(bundle_schema, format_checker=FormatChecker())
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = root / "store"
            (root / "design.txt").write_text("Protocol version 7 is mandatory.\n")
            for operation, arguments in [
                ("init", {}), ("project_add", {"project_id": "api", "root": temp}),
                ("ingest", {"project_id": "api", "patterns": ["design.txt"]}),
            ]:
                response = invoke(store, operation, arguments)
                result_validator.validate(response)
                self.assertTrue(response["ok"], response)
            response = invoke(store, "bundle", {"project_id": "api", "task": "Resume protocol implementation"})
            result_validator.validate(response)
            bundle_validator.validate(response["data"])
            self.assertIn("Protocol version 7", response["data"]["records"][0]["record_surface"]["current_state"])
            self.assertEqual(response["data"]["records"][0]["status"], "draft")
            self.assertEqual(response["data"]["budget"]["used_bytes"], len(json.dumps(response, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()))
            # Consumer validation must reject missing debt disclosure and a
            # pretty but contract-free source record, regardless of output code.
            for field in ("debt", "stale_candidates", "omitted"):
                broken = copy.deepcopy(response["data"])
                del broken["manifest"][field]
                self.assertTrue(list(bundle_validator.iter_errors(broken)))
            broken = copy.deepcopy(response["data"])
            del broken["records"][0]["contracts"]
            self.assertTrue(list(bundle_validator.iter_errors(broken)))
            error = invoke(store, "capture", {"project_id": "api", "record": {}})
            result_validator.validate(error)
            self.assertFalse(error["ok"])
            error["ok"] = True
            self.assertTrue(list(result_validator.iter_errors(error)))


if __name__ == "__main__":
    unittest.main()
