import unittest

try:
    from backend.report import normalize_apipoint_report
except ImportError:
    from report import normalize_apipoint_report


class ApiPointReportNormalizationTests(unittest.TestCase):
    def test_extracts_documented_mileage_shape(self):
        report = normalize_apipoint_report({
            "probeg": {"error": False, "result": {"mileage": 120000}}
        }, vin="Y4K8844WXKB001247")
        self.assertEqual(report["vehicle"]["vin"], "Y4K8844WXKB001247")
        self.assertEqual(report["sections"]["mileage"]["status"], "found")
        self.assertEqual(
            report["sections"]["mileage"]["data"]["result"]["mileage"],
            120000,
        )

    def test_does_not_mark_unknown_sections_as_clean(self):
        report = normalize_apipoint_report({"opaque_provider_section": {"value": 1}})
        self.assertEqual(report["sections"]["accidents"]["status"], "not_connected")

    def test_marks_explicit_provider_error(self):
        report = normalize_apipoint_report({"dtp": {"error": True, "result": []}})
        self.assertEqual(report["sections"]["accidents"]["status"], "error")

    def test_empty_recognized_section_is_not_found(self):
        report = normalize_apipoint_report({"probeg": {"error": False, "result": []}})
        self.assertEqual(report["sections"]["mileage"]["status"], "not_found")


if __name__ == "__main__":
    unittest.main()
