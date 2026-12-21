import json
import unittest

from datetime import datetime, timezone

from varda.integraatiovirheet import aggregate_virheryhmat


class AggregateVirheryhmatTests(unittest.TestCase):
    def setUp(self):
        self.timestamps = {hour: datetime(2026, 12, 5, hour, 0, tzinfo=timezone.utc) for hour in range(24)}

    def row(self, vakajarjestaja_id=1, body=None, hour=10, response_code=400, request_method="POST", endpoint="/api/v1/x/"):
        return {
            "vakajarjestaja_id": vakajarjestaja_id,
            "request_method": request_method,
            "request_url_simple": endpoint,
            "response_code": response_code,
            "response_body": body,
            "timestamp": self.timestamps[hour],
        }

    @staticmethod
    def body(**fields):
        return json.dumps(fields)

    @staticmethod
    def error(code, description="Sensitive description"):
        return {"error_code": code, "description": description}

    def test_same_group_counts_and_tracks_timestamp_bounds_and_max_status(self):
        rows = [
            self.row(body=self.body(a=self.error("GE001")), hour=12),
            self.row(body=self.body(a=self.error("GE001")), hour=10, response_code=403),
        ]

        result = aggregate_virheryhmat(rows)

        self.assertEqual(len(result), 1)
        group = result[0]
        self.assertEqual(group["count"], 2)
        self.assertEqual(group["first_timestamp"], self.timestamps[10])
        self.assertEqual(group["last_timestamp"], self.timestamps[12])
        self.assertEqual(group["response_code"], 403)

    def test_list_indices_normalize_and_duplicate_group_counts_once_per_request(self):
        body = self.body(
            contacts={
                "0": {"email": [self.error("GE001")]},
                "1": {"email": [self.error("GE001")]},
            }
        )

        result = aggregate_virheryhmat([self.row(body=body)])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kentta"], "contacts[].email")
        self.assertEqual(result[0]["count"], 1)

    def test_different_errors_make_separate_groups(self):
        result = aggregate_virheryhmat([self.row(body=self.body(a=self.error("GE001"), b=self.error("GE002")))])

        self.assertEqual([(group["error_code"], group["count"]) for group in result], [("GE001", 1), ("GE002", 1)])

    def test_organisations_remain_separate_and_output_is_payload_free(self):
        body = self.body(a=self.error("GE001"))
        result = aggregate_virheryhmat(
            [
                self.row(vakajarjestaja_id=2, body=body),
                self.row(vakajarjestaja_id=1, body=body),
            ]
        )

        self.assertEqual([group["vakajarjestaja_id"] for group in result], [1, 2])
        expected_keys = {
            "vakajarjestaja_id",
            "request_method",
            "request_url_simple",
            "error_code",
            "kentta",
            "response_code",
            "count",
            "first_timestamp",
            "last_timestamp",
        }
        self.assertTrue(all(set(group) == expected_keys for group in result))
        self.assertNotIn("response_body", repr(result))
        self.assertNotIn("Sensitive description", repr(result))

    def test_generator_input_and_empty_input(self):
        rows = (self.row(body=self.body(a=self.error("GE001")), hour=hour) for hour in (10, 12))

        result = aggregate_virheryhmat(rows)

        self.assertEqual(result[0]["count"], 2)
        self.assertEqual(aggregate_virheryhmat(iter(())), [])


if __name__ == "__main__":
    unittest.main()
