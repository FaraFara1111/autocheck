import unittest

try:
    from backend.report import apipoint_report_has_data, normalize_apipoint_report
except ImportError:
    from report import apipoint_report_has_data, normalize_apipoint_report


class ApiPointReportNormalizationTests(unittest.TestCase):
    def test_extracts_documented_mileage_shape(self):
        report = normalize_apipoint_report({
            "probeg": {"error": False, "result": {"mileage": 120000}}
        }, vin="Y4K8844WXKB001247")
        self.assertEqual(report["vehicle"]["vin"], "Y4K8844WXKB001247")
        self.assertEqual(report["sections"]["mileage"]["status"], "found")
        self.assertEqual(
            report["sections"]["mileage"]["data"]["mileage"],
            120000,
        )

    def test_decodes_json_string_with_registration_periods(self):
        report = normalize_apipoint_report({
            "gibddhistory": {
                "error": False,
                "result": '{\"RequestResult\": {\"vehicle_brandmodel\": \"LADA 2110\", \"vehicle_releaseyear\": \"2005\", \"periods\": [{\"ownerType\": \"физическое лицо\", \"startDate\": \"01.01.2020\", \"endDate\": \"\"}]}}',
            }
        })
        self.assertEqual(report["vehicle"]["make"], "LADA")
        self.assertEqual(report["vehicle"]["model"], "2110")
        self.assertEqual(report["vehicle"]["year"], "2005")
        self.assertEqual(report["sections"]["owners"]["status"], "found")
        self.assertEqual(report["sections"]["owners"]["data"]["periods"][0]["ownerType"], "физическое лицо")

    def test_maps_documented_apipoint_source_names(self):
        report = normalize_apipoint_report({
            "dtp": {"error": False, "dtpData": {"accident": [{"type": "Столкновение"}], "hasDtp": True}},
            "restrict": {"error": False, "hasRestrict": True, "records": [{"type": "Запрет"}]},
            "leasing": {"error": False, "result": [{"OwnerType": "Юридическое лицо"}]},
            "customs": {"error": False, "result": [{"Country": "Республика Беларусь"}]},
            "utilization": {"error": False, "result": {"status": "paid"}},
            "gai": {"error": False, "result": {"status": "ok"}},
            "servicemaintenance": {"error": False, "result": [{"Type": "ТО"}]},
        })
        self.assertEqual(report["sections"]["accidents"]["status"], "found")
        self.assertEqual(report["sections"]["restrictions"]["status"], "found")
        self.assertEqual(report["sections"]["leasing"]["status"], "found")
        self.assertEqual(report["sections"]["customs"]["status"], "found")
        self.assertEqual(report["sections"]["utilization"]["status"], "found")
        self.assertEqual(report["sections"]["gibdd_status"]["status"], "found")
        self.assertEqual(report["sections"]["technical_inspections"]["status"], "found")

    def test_maps_documented_fullapi_aggregate_shape(self):
        report = normalize_apipoint_report({
            "fullapi": {"error": False, "result": {"vininfo": {
                "reghistory": {
                    "markaModel": "ФОРД ФОКУС", "marka": "FORD", "year": "2001",
                    "color": "КРАСНЫЙ", "engineVolume": "1498.0", "enginePower": "149.6",
                    "engineNumber": "ENG123", "engineType": "GASOLINE",
                    "gearType": "FORWARD", "transmission": "AUTOMATIC", "pts": "16ОР000000",
                    "ownerShipPeriod": [{"from": "31.12.1998", "to": "31.12.2000", "ownerType": "Физическое лицо"}],
                },
                "dtp": {"hasDtp": True, "accident": [{"type": "Столкновение"}]},
                "restrict": {"hasRestrict": True, "records": [{"type": "Запрет на снятие с учета"}]},
            }}}
        })
        self.assertEqual(report["vehicle"]["make"], "FORD")
        self.assertEqual(report["vehicle"]["model"], "ФОКУС")
        self.assertEqual(report["vehicle"]["year"], "2001")
        self.assertEqual(report["vehicle"]["engine_volume"], "1498.0")
        self.assertEqual(report["vehicle"]["engine_number"], "ENG123")
        self.assertEqual(report["vehicle"]["engine_type"], "GASOLINE")
        self.assertEqual(report["vehicle"]["gear_type"], "FORWARD")
        self.assertEqual(report["vehicle"]["transmission"], "AUTOMATIC")
        self.assertEqual(report["vehicle"]["pts"], "16ОР000000")
        self.assertEqual(report["sections"]["owners"]["status"], "found")
        self.assertEqual(report["sections"]["accidents"]["status"], "found")
        self.assertEqual(report["sections"]["restrictions"]["status"], "found")
        self.assertTrue(apipoint_report_has_data({
            "fullapi": {"error": False, "result": {"vininfo": {
                "dtp": {"hasDtp": True, "accident": [{"type": "Столкновение"}]}
            }}}
        }))

    def test_marks_negative_provider_flags_as_not_found(self):
        report = normalize_apipoint_report({
            "dtp": {"error": False, "dtpData": {"hasDtp": False, "accident": []}},
            "restrict": {"error": False, "hasRestrict": False, "records": []},
            "zalog": {"error": False, "result": {"vin": "Y4K8844WXKB001247", "zalog": False}},
            "wanted": {"count": 0, "status": 200, "message": "В розыске не найдено"},
        })
        self.assertEqual(report["sections"]["accidents"]["status"], "not_found")
        self.assertEqual(report["sections"]["restrictions"]["status"], "not_found")
        self.assertEqual(report["sections"]["pledge"]["status"], "not_found")
        self.assertEqual(report["sections"]["wanted"]["status"], "not_found")

    def test_does_not_mark_unknown_sections_as_clean(self):
        report = normalize_apipoint_report({"opaque_provider_section": {"value": 1}})
        self.assertEqual(report["sections"]["accidents"]["status"], "not_connected")

    def test_marks_explicit_provider_error(self):
        report = normalize_apipoint_report({"dtp": {"error": True, "result": []}})
        self.assertEqual(report["sections"]["accidents"]["status"], "error")

    def test_empty_recognized_section_is_not_found(self):
        report = normalize_apipoint_report({"probeg": {"error": False, "result": []}})
        self.assertEqual(report["sections"]["mileage"]["status"], "not_found")

    def test_utilization_status_is_report_data_not_transport_metadata(self):
        payload = {"utilization": {"error": False, "result": {"status": "paid"}}}
        report = normalize_apipoint_report(payload)
        self.assertEqual(report["sections"]["utilization"]["status"], "found")
        self.assertTrue(apipoint_report_has_data(payload))

    def test_empty_transport_metadata_is_not_report_data(self):
        payload = {"dtp": {"error": False, "status": "ok", "message": "done"}}
        self.assertFalse(apipoint_report_has_data(payload))

    def test_confirmed_negative_flag_is_still_a_substantive_result(self):
        payload = {"dtp": {"error": False, "dtpData": {"hasDtp": False, "accident": []}}}
        report = normalize_apipoint_report(payload)
        self.assertEqual(report["sections"]["accidents"]["status"], "not_found")
        self.assertTrue(apipoint_report_has_data(payload))



    def test_strips_nested_transport_metadata_and_rejects_metadata_only_result(self):
        payload = {
            "dtp": {
                "error": False,
                "result": {
                    "Error": False,
                    "Credate": "0001-01-01T00:00:00",
                    "IsSrvAvail": False,
                    "NeedUpdate": False,
                },
            }
        }
        report = normalize_apipoint_report(payload)
        self.assertEqual(report["sections"]["accidents"]["status"], "not_found")
        self.assertIsNone(report["sections"]["accidents"]["data"])
        self.assertFalse(apipoint_report_has_data(payload))


    def test_direct_boolean_pledge_flag_is_reported_correctly(self):
        positive = normalize_apipoint_report({"zalog": True})
        negative = normalize_apipoint_report({"zalog": False})
        self.assertEqual(positive["sections"]["pledge"]["status"], "found")
        self.assertEqual(negative["sections"]["pledge"]["status"], "not_found")
        self.assertTrue(apipoint_report_has_data({"zalog": False}))


if __name__ == "__main__":
    unittest.main()
