import datetime
import json

from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.schemas.openapi import SchemaGenerator

from varda.enums.kayttajatyyppi import Kayttajatyyppi
from varda.models import Organisaatio, Z3_AdditionalCasUserFields, Z6_RequestLog
from varda.permission_groups import get_oph_yllapitaja_group_name
from varda.unit_tests.test_utils import SetUpTestClient, assert_status_code
from varda.viewsets_reporting import RequestSummaryIntegraatiovirheetViewSet

URL = "/api/reporting/v1/request-summary/integraatiovirheet/"
SECRET = "Salainen arvo 010101A123B"
MULTI_ERROR_BODY = json.dumps(
    {
        "contacts": {
            "0": {"email": [{"error_code": "GE001", "description": SECRET}]},
            "1": {"email": [{"error_code": "GE001", "description": SECRET}]},
        },
        "a": [{"error_code": "GE002", "description": SECRET}],
    }
)


class IntegraatiovirheetDbTests(TestCase):
    fixtures = ["fixture_basics"]

    def setUp(self):
        Z6_RequestLog.objects.all().delete()
        self.org_1 = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.34683023489")
        self.org_2 = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        self.palvelu_user = self._create_user("iv-palvelu", Kayttajatyyppi.PALVELU.value)
        self.virkailija_user = self._create_user("iv-virkailija", Kayttajatyyppi.VIRKAILIJA.value)
        oph_user = User.objects.create_user(username="iv-oph-user")
        oph_user.groups.add(Group.objects.get_or_create(name=get_oph_yllapitaja_group_name())[0])
        self.oph_client = SetUpTestClient(oph_user.username).client()
        self.today = timezone.localdate()

    @staticmethod
    def _create_user(username, kayttajatyyppi):
        user = User.objects.create_user(username=username)
        Z3_AdditionalCasUserFields.objects.create(user=user, kayttajatyyppi=kayttajatyyppi, henkilo_oid="")
        return user

    def _log(self, org=None, user=None, method="POST", code=400, body=MULTI_ERROR_BODY, days_ago=0, timestamp=None):
        log = Z6_RequestLog.objects.create(
            request_url="/api/v1/lapset/123/",
            request_method=method,
            request_body=SECRET,
            response_code=code,
            response_body=body,
            vakajarjestaja=org,
            user=user or self.palvelu_user,
            lahdejarjestelma="1",
        )
        if days_ago:
            timestamp = timezone.now() - datetime.timedelta(days=days_ago)
        if timestamp:
            # timestamp is auto_now, so it can only be backdated with a queryset update
            Z6_RequestLog.objects.filter(id=log.id).update(timestamp=timestamp)

    @staticmethod
    def _at(day, hour=0, minute=0, second=0):
        return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute, second)))

    def _get_report(self, query=""):
        resp = self.oph_client.get(f"{URL}{query}")
        assert_status_code(resp, status.HTTP_200_OK)
        return resp

    def test_one_request_with_several_errors_counts_once_and_other_requests_are_excluded(self):
        self._log(org=self.org_1)
        self._log(org=self.org_1, user=self.virkailija_user)  # interactive user
        self._log(org=None)  # no organisation
        for code in (200, 201, 202, 204):
            self._log(org=self.org_1, code=code)
        self._log(org=self.org_1, method="GET")  # read requests are not integration errors

        resp = self._get_report()
        data = json.loads(resp.content)

        self.assertEqual(data["summary_date_before"], self.today.isoformat())
        self.assertEqual(data["summary_date_after"], (self.today - datetime.timedelta(days=29)).isoformat())
        self.assertEqual(len(data["organisaatiot"]), 1)
        organisaatio = data["organisaatiot"][0]
        self.assertEqual(organisaatio["vakajarjestaja_oid"], self.org_1.organisaatio_oid)
        self.assertEqual(organisaatio["failed_count"], 1)
        self.assertEqual(organisaatio["lahdejarjestelmat"], ["1"])
        self.assertEqual(
            sorted((v["error_code"], v["kentta"], v["count"], v["request_url_simple"]) for v in organisaatio["virheet"]),
            [("GE001", "contacts[].email", 1, "/api/v1/lapset/*/"), ("GE002", "a", 1, "/api/v1/lapset/*/")],
        )
        self.assertEqual(organisaatio["virheet"][0]["http_status_kuvaus"], "Virheellinen pyyntö")
        self.assertNotIn("Salainen", resp.content.decode("utf-8"))
        self.assertNotIn("010101A123B", resp.content.decode("utf-8"))

    def test_organisations_are_ordered_by_failed_count_and_limited_to_top_5(self):
        self._log(org=self.org_1)
        self._log(org=self.org_2, code=500, body="")
        self._log(org=self.org_2, code=500, body="")
        other_orgs = list(Organisaatio.objects.exclude(id__in=[self.org_1.id, self.org_2.id])[:4])
        self.assertEqual(len(other_orgs), 4)
        for org in other_orgs:
            self._log(org=org, days_ago=1)

        organisaatiot = json.loads(self._get_report().content)["organisaatiot"]

        self.assertEqual(len(organisaatiot), 5)
        self.assertEqual(organisaatiot[0]["vakajarjestaja_oid"], self.org_2.organisaatio_oid)
        self.assertEqual(organisaatiot[0]["failed_count"], 2)
        self.assertEqual(
            [(v["error_code"], v["kentta"], v["count"]) for v in organisaatiot[0]["virheet"]], [("HTTP 500", None, 2)]
        )
        self.assertEqual(organisaatiot[0]["virheet"][0]["http_status_kuvaus"], "Palvelinvirhe")
        self.assertEqual(organisaatiot[0]["virheet_laskettu_pyynnoista"], 2)

    def test_date_range_filters_requests(self):
        self._log(org=self.org_1, days_ago=3)
        self._log(org=self.org_1)
        today = self.today.isoformat()
        three_days_ago = (self.today - datetime.timedelta(days=3)).isoformat()
        ten_days_ago = (self.today - datetime.timedelta(days=10)).isoformat()

        only_today = json.loads(self._get_report(f"?summary_date_after={today}&summary_date_before={today}").content)
        self.assertEqual(only_today["organisaatiot"][0]["failed_count"], 1)

        both = json.loads(self._get_report(f"?summary_date_after={three_days_ago}").content)
        self.assertEqual(both["organisaatiot"][0]["failed_count"], 2)

        none = json.loads(self._get_report(f"?summary_date_before={ten_days_ago}").content)
        self.assertEqual(none["organisaatiot"], [])

    def test_date_range_includes_whole_days_at_both_ends(self):
        first_day = self.today - datetime.timedelta(days=6)
        last_day = self.today - datetime.timedelta(days=4)
        self._log(org=self.org_1, timestamp=self._at(first_day - datetime.timedelta(days=1), 23, 59, 59))
        self._log(org=self.org_1, timestamp=self._at(first_day))
        self._log(org=self.org_1, timestamp=self._at(last_day, 23, 59, 59))
        self._log(org=self.org_1, timestamp=self._at(last_day + datetime.timedelta(days=1)))

        query = f"?summary_date_after={first_day.isoformat()}&summary_date_before={last_day.isoformat()}"
        organisaatiot = json.loads(self._get_report(query).content)["organisaatiot"]

        self.assertEqual(organisaatiot[0]["failed_count"], 2)

    def test_endpoint_rejects_range_longer_than_90_days(self):
        before = self.today
        self._get_report(f"?summary_date_after={(before - datetime.timedelta(days=89)).isoformat()}")

        resp = self.oph_client.get(f"{URL}?summary_date_after={(before - datetime.timedelta(days=90)).isoformat()}")
        assert_status_code(resp, status.HTTP_400_BAD_REQUEST)
        self.assertIn("GE019", resp.content.decode("utf-8"))

    def test_error_groups_are_parsed_from_newest_requests_only(self):
        self._log(org=self.org_1, code=500, body="", days_ago=2)
        self._log(org=self.org_1, days_ago=1)
        self._log(org=self.org_1)

        with mock.patch.object(RequestSummaryIntegraatiovirheetViewSet, "max_parsed_rows_per_organisation", 2):
            organisaatio = json.loads(self._get_report().content)["organisaatiot"][0]

        self.assertEqual(organisaatio["failed_count"], 3)
        self.assertEqual(organisaatio["virheet_laskettu_pyynnoista"], 2)
        self.assertNotIn("HTTP 500", [virhe["error_code"] for virhe in organisaatio["virheet"]])
        self.assertTrue(all(virhe["count"] == 2 for virhe in organisaatio["virheet"]))

    def test_endpoint_rejects_inverted_range(self):
        resp = self.oph_client.get(f"{URL}?summary_date_after=2026-12-05&summary_date_before=2026-12-01")
        assert_status_code(resp, status.HTTP_400_BAD_REQUEST)
        self.assertIn("MI004", resp.content.decode("utf-8"))

    def test_endpoint_is_oph_only(self):
        for username in ("tester2", "iv-palvelu"):
            with self.subTest(username=username):
                resp = SetUpTestClient(username).client().get(URL)
                assert_status_code(resp, status.HTTP_403_FORBIDDEN)

    def test_schema_generation_accepts_viewset(self):
        resp = self.client.get("/api/julkinen/v1/swagger/", HTTP_ACCEPT="application/json")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertIn("/reporting/v1/request-summary/integraatiovirheet/", resp.json()["paths"])

        # /api/v1/schema/ already fails on other endpoints, so check only this view's OpenAPI operation
        generator = SchemaGenerator()
        generator._initialise_endpoints()
        _, endpoints = generator._get_paths_and_endpoints(None)
        path, method, view = next(endpoint for endpoint in endpoints if endpoint[0] == URL)
        operation = view.schema.get_operation(path, method)
        self.assertIn("200", operation["responses"])
