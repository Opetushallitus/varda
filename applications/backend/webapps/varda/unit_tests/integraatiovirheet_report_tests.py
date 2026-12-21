import unittest

from datetime import date, datetime, timezone

from varda.integraatiovirheet import AikavaliLiianPitka, resolve_aikavali, valitse_top_virheet


class ResolveAikavaliTests(unittest.TestCase):
    def test_default_is_today_and_previous_29_days(self):
        self.assertEqual(resolve_aikavali(date(2026, 12, 16), None, None), (date(2026, 11, 17), date(2026, 12, 16)))

    def test_default_after_is_relative_to_given_before(self):
        self.assertEqual(resolve_aikavali(date(2026, 12, 16), None, date(2026, 12, 5)), (date(2026, 11, 6), date(2026, 12, 5)))

    def test_given_range_and_single_day_are_kept(self):
        self.assertEqual(
            resolve_aikavali(date(2026, 12, 16), date(2026, 12, 1), date(2026, 12, 5)), (date(2026, 12, 1), date(2026, 12, 5))
        )
        self.assertEqual(
            resolve_aikavali(date(2026, 12, 16), date(2026, 12, 5), date(2026, 12, 5)), (date(2026, 12, 5), date(2026, 12, 5))
        )

    def test_after_before_raises(self):
        with self.assertRaises(ValueError):
            resolve_aikavali(date(2026, 12, 16), date(2026, 12, 5), date(2026, 12, 1))

    def test_range_of_at_most_90_days_is_allowed(self):
        self.assertEqual(
            resolve_aikavali(date(2026, 12, 16), date(2026, 9, 18), date(2026, 12, 16)), (date(2026, 9, 18), date(2026, 12, 16))
        )
        with self.assertRaises(AikavaliLiianPitka):
            resolve_aikavali(date(2026, 12, 16), date(2026, 9, 17), date(2026, 12, 16))


class ValitseTopVirheetTests(unittest.TestCase):
    @staticmethod
    def row(code, count=1, hour=1, method="POST", field="a"):
        timestamp = datetime(2026, 12, 5, hour, tzinfo=timezone.utc)
        return {
            "vakajarjestaja_id": 1,
            "request_method": method,
            "request_url_simple": "/u/",
            "error_code": code,
            "kentta": field,
            "response_code": 400,
            "count": count,
            "first_timestamp": timestamp,
            "last_timestamp": timestamp,
        }

    def test_limit_ordering_ties_and_safe_description(self):
        rows = [
            self.row("E1", 1, 1),
            self.row("E2", 9, 1),
            self.row("E3", 5, 2),
            self.row("E4", 5, 3),
            self.row("E5", 2, 1),
            self.row("E6", 2, 1, "PATCH"),
            self.row("E7", 2, 1, "DELETE", None),
            self.row("E8", 2, 1, "DELETE", "b"),
        ]
        result = valitse_top_virheet(rows)
        self.assertEqual(list(result), [1])
        top = result[1]
        self.assertEqual([row["error_code"] for row in top], ["E2", "E4", "E3", "E7", "E8"])
        self.assertEqual(top[0]["http_status_kuvaus"], "Virheellinen pyyntö")
        self.assertNotIn("vakajarjestaja_id", top[0])
        self.assertNotIn("http_status_kuvaus", rows[1])
        self.assertEqual(len(valitse_top_virheet(rows, limit=2)[1]), 2)
        self.assertEqual(valitse_top_virheet([]), {})


if __name__ == "__main__":
    unittest.main()
