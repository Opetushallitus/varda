import unittest

from varda.integraatiovirheet import get_http_status_kuvaus, parse_virheryhmat


class IntegraatiovirheetParsingTests(unittest.TestCase):
    def test_nested_list_indices_collapse(self):
        body = '{"contacts":{"0":{"email":[{"error_code":"GE001"}]},"1":{"email":[{"error_code":"GE001"}]}}}'
        self.assertEqual(parse_virheryhmat(body, 400), [("GE001", "contacts[].email")])

    def test_error_fields_and_non_field_errors(self):
        body = '{"a":[{"error_code":"GE001"}],"errors":[{"error_code":"GE002"}]}'
        self.assertEqual(parse_virheryhmat(body, 400), [("GE001", "a"), ("GE002", None)])
        self.assertEqual(parse_virheryhmat('{"detail":"Method not allowed"}', 405), [("HTTP 405", None)])
        self.assertEqual(parse_virheryhmat('{"non_field_errors":[{"error_code":"GE001"}]}', 400), [("GE001", None)])
        self.assertEqual(parse_virheryhmat('{"x":{"0":{"detail":[{"error_code":"MI004"}]}}}', 400), [("MI004", "x[]")])
        self.assertEqual(parse_virheryhmat('{"x":{"0":{"errors":[{"error_code":"MI004"}]}}}', 400), [("MI004", "x[]")])

    def test_plain_messages_and_fallback_bodies(self):
        self.assertEqual(parse_virheryhmat('{"kentta":["plain text"]}', 400), [("HTTP 400", "kentta")])
        for body, code in (("", 500), (None, 500), ("   ", 500), ("not json", 502), ("[1]", 400), ("{}", 400)):
            with self.subTest(body=body):
                self.assertEqual(parse_virheryhmat(body, code), [(f"HTTP {code}", None)])

    def test_duplicates_sorting_and_nested_lists(self):
        self.assertEqual(parse_virheryhmat('{"a":[{"error_code":"GE001"},{"error_code":"GE001"}]}', 400), [("GE001", "a")])
        self.assertEqual(
            parse_virheryhmat('{"b":[{"error_code":"GE001"}],"a":[{"error_code":"GE001"}]}', 400),
            [("GE001", "a"), ("GE001", "b")],
        )
        self.assertEqual(
            parse_virheryhmat('{"children":[{"name":[{"error_code":"GE003"}]}]}', 400), [("GE003", "children[].name")]
        )

    def test_codes_and_paths_are_bounded_and_payload_text_is_omitted(self):
        body = '{"a":[{"error_code":"' + "X" * 80 + '","description":"Salainen arvo"}]}'
        result = parse_virheryhmat(body, 400)
        self.assertEqual(len(result[0][0]), 50)
        self.assertNotIn("Salainen", repr(result))
        self.assertEqual(parse_virheryhmat('{"f":{"error_code":"GE004"}}', 400), [("GE004", "f")])
        self.assertEqual(parse_virheryhmat('{"x":{"²":[{"error_code":"GE001"}]}}', 400), [("GE001", "x.²")])

    def test_http_status_descriptions(self):
        self.assertEqual(get_http_status_kuvaus(403), "Ei käyttöoikeutta")
        self.assertEqual(get_http_status_kuvaus(418), "Pyyntövirhe (HTTP 418)")
        self.assertEqual(get_http_status_kuvaus(599), "Palvelinvirhe (HTTP 599)")
        self.assertEqual(get_http_status_kuvaus(302), "Tuntematon virhe (HTTP 302)")


if __name__ == "__main__":
    unittest.main()
