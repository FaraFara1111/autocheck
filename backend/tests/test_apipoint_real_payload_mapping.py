import unittest

try:
    from backend.report import normalize_apipoint_report
except ImportError:
    from report import normalize_apipoint_report


class ApiPointRealPayloadMappingTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "vininfo": {
                "reghistory": {
                    "ownerShipPeriod": [{"from": "15.04.2008", "to": "19.10.2012"}],
                    "marka": "MITSUBISHI",
                    "markaModel": "МИЦУБИСИ ЛАНСЕР 2.0",
                    "year": "2007",
                },
                "dtp": {"accident": [{"type": "Столкновение"}], "hasDtp": True},
                "restrict": {"records": [], "hasRestrict": False},
                "search": {"records": [], "isSearch": False},
                "zalogreestr": "В реестре залогов запись с VIN не найдена.",
                "osago": "Компания: РЕСО-Гарантия",
                "decoding": {"Марка": "MITSUBISHI", "Модель": "Lancer"},
                "eaisto": [{"num": "068411042301598", "date": 1683331200}],
                "autonumber": [{"source": "avito.ru", "images": [{"url": "https://apipoint.ru/trk/an/image/ResizeImg?id=test"}]}],
                "offer": [{"source": "drom.ru"}],
            },
            "gibdd": [{"gosnomer": "К558ЕР97"}],
        }

    def test_maps_actual_apipoint_keys_and_confirmed_negative_results(self):
        report = normalize_apipoint_report(self.payload, vin="JMBSTCY4A8U004663")
        sections = report["sections"]

        self.assertEqual(sections["owners"]["status"], "found")
        self.assertEqual(sections["accidents"]["status"], "found")
        self.assertEqual(sections["restrictions"]["status"], "not_found")
        self.assertEqual(sections["wanted"]["status"], "not_found")
        self.assertEqual(sections["pledge"]["status"], "not_found")
        self.assertEqual(sections["technical_inspections"]["status"], "found")
        self.assertEqual(sections["insurance"]["status"], "found")
        self.assertEqual(sections["ads"]["status"], "found")
        self.assertEqual(sections["ads"]["data"][0]["source"], "avito.ru")
        self.assertEqual(sections["gibdd_status"]["status"], "found")
        self.assertEqual(sections["gibdd_status"]["data"][0]["gosnomer"], "К558ЕР97")
        self.assertEqual(sections["ads"]["data"][-1]["source"], "drom.ru")
        self.assertEqual(sections["vin_decode"]["data"]["Марка"], "MITSUBISHI")
        self.assertEqual(sections["owners"]["data"][0]["from"], "15.04.2008")

    def test_extracts_explicit_odometer_reading_from_eaisto(self):
        payload = {
            "vininfo": {
                "eaisto": [
                    {"num": "inspection-1", "date": 1683331200, "probeg": 142500}
                ]
            }
        }
        section = normalize_apipoint_report(payload)["sections"]["mileage"]
        self.assertEqual(section["status"], "found")
        self.assertEqual(section["source"], "ApiPoint / ЕАИСТО")
        self.assertEqual(section["data"][0]["readings"][0]["value"], 142500)

    def test_does_not_invent_mileage_when_eaisto_has_no_odometer_reading(self):
        payload = {"vininfo": {"eaisto": [{"num": "inspection-1", "date": 1683331200}]}}
        section = normalize_apipoint_report(payload)["sections"]["mileage"]
        self.assertEqual(section["status"], "not_connected")
        self.assertIsNone(section["data"])

    def test_maps_dedicated_mileage_history_and_vin_listing_history(self):
        payload = {
            "vininfo": {
                "probeg2": {
                    "error": False,
                    "result": [
                        {"Probeg": 180000, "DateString": "11.08.2017", "SourceName": "из техосмотра"}
                    ],
                },
                "offerbyvin": {
                    "error": False,
                    "result": {
                        "offerList": [
                            {"Distance": 190000, "Credate": "2020-05-01", "Url": "https://example.test/car"}
                        ]
                    },
                },
            }
        }
        sections = normalize_apipoint_report(payload)["sections"]
        self.assertEqual(sections["mileage"]["status"], "found")
        self.assertEqual(sections["mileage"]["data"][0]["Probeg"], 180000)
        self.assertEqual(sections["ads"]["status"], "found")
        self.assertEqual(sections["ads"]["data"][0]["Distance"], 190000)
        self.assertEqual(sections["ads"]["data"][0]["Url"], "https://example.test/car")
        listing_reading = next(item for item in sections["mileage"]["data"] if item.get("source") == "Историческое объявление")
        self.assertEqual(listing_reading["mileage"], 190000)
        self.assertEqual(listing_reading["date"], "2020-05-01")

    def test_empty_search_result_is_not_reported_as_unconnected(self):
        payload = {"vininfo": {"search": {"records": [], "isSearch": False}}}
        section = normalize_apipoint_report(payload)["sections"]["wanted"]
        self.assertEqual(section["status"], "not_found")


if __name__ == "__main__":
    unittest.main()
