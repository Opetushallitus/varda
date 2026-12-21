import datetime
import json
import tempfile
import time

from unittest import mock

from django.contrib.auth.models import Group, User
from django.db import DEFAULT_DB_ALIAS
from django.test import TestCase, override_settings
from django.utils import timezone
from drf_yasg import openapi
from rest_framework import status
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate

from varda.constants import MAXIMUM_ASIAKASMAKSU
from varda.custom_swagger import PublicSchemaGenerator
from varda.enums.change_type import ChangeType
from varda.enums.data_access_type import DataAccessType
from varda.enums.error_messages import ErrorMessages
from varda.enums.koodistot import Koodistot
from varda.enums.reporting import ReportStatus
from varda.enums.supported_language import SupportedLanguage
from varda.excel_export.constants import ExcelReportSubtype, ExcelReportType
from varda.excel_export.reports.puutteelliset import (
    PuutteellisetLapsiReportGenerator,
    PuutteellisetToimipaikkaReportGenerator,
    PuutteellisetTyontekijaReportGenerator,
    load_puutteelliset_data,
)
from varda.excel_export.storage import store_tyontekijatiedot_json
from varda.misc import decrypt_excel_report_password, decrypt_henkilotunnus, encrypt_string
from varda.models import (
    Henkilo,
    KieliPainotus,
    Lapsi,
    Maksutieto,
    Organisaatio,
    Palvelussuhde,
    PidempiPoissaolo,
    Taydennyskoulutus,
    TaydennyskoulutusTyontekija,
    ToiminnallinenPainotus,
    Toimipaikka,
    Tukipaatos,
    Tutkinto,
    Tyontekija,
    Tyoskentelypaikka,
    Varhaiskasvatuspaatos,
    Varhaiskasvatussuhde,
    VuokrattuHenkilosto,
    Z2_Code,
    Z3_AdditionalCasUserFields,
    Z4_CasKayttoOikeudet,
    Z5_AuditLog,
    Z6_RequestLog,
    Z8_ExcelReport,
    Z12_DataAccessLog,
)
from varda.permission_groups import get_oph_yllapitaja_group_name
from varda.permissions import get_related_organisaatio_for_user, user_permission_groups_in_organization
from varda.request_logging import save_data_access_log
from varda.unit_tests.test_utils import (
    SetUpTestClient,
    assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed,
    assert_status_code,
    assert_validation_error,
    mock_admin_user,
    mock_date_decorator_factory,
)
from varda.viewsets_reporting import MassahakuExcelReportViewSet

kela_headers = {
    "HTTP_X_SSL_Authenticated": "SUCCESS",
    "HTTP_X_SSL_User_DN": "CN=kela cert,O=user1 company,ST=Some-State,C=FI",
}
avi_headers = {
    "HTTP_X_SSL_Authenticated": "SUCCESS",
    "HTTP_X_SSL_User_DN": "CN=avi.fi,O=user1 company,ST=Some-State,C=FI",
}
karvi_headers = {
    "HTTP_X_SSL_Authenticated": "SUCCESS",
    "HTTP_X_SSL_User_DN": "CN=karvi.fi,O=user1 company,ST=Some-State,C=FI",
}
oph_headers = {
    "HTTP_X_SSL_Authenticated": "SUCCESS",
    "HTTP_X_SSL_User_DN": "CN=oph.fi,O=user1 company,ST=Some-State,C=FI",
}

kela_base_url = "/api/reporting/v2/kela/etuusmaksatus/"


class MassahakuExcelReportCreateTests(TestCase):
    fixtures = ["fixture_basics"]

    def setUp(self):
        self.factory = APIRequestFactory()
        self.organization = Organisaatio.objects.first()
        self.user = User.objects.create_user(username="massahaku-service-user")
        Z3_AdditionalCasUserFields.objects.create(user=self.user, kayttajatyyppi="PALVELU")
        self.group_prefix = f"{Z4_CasKayttoOikeudet.RAPORTTIEN_KATSELIJA}_"
        self.group, _ = Group.objects.get_or_create(name=f"{self.group_prefix}{self.organization.organisaatio_oid}")
        self.user.groups.add(self.group)

    def _post(self, data):
        request = self.factory.post("/massahaku/", data, format="json")
        force_authenticate(request, user=self.user)
        return MassahakuExcelReportViewSet.as_view({"post": "create"})(request)

    def _annual_payload(self, subtype=ExcelReportSubtype.ALL.value):
        return {
            "report_type": ExcelReportType.VUOSIRAPORTTI.value,
            "report_subtype": subtype,
            "target_date": "2025-12-31",
            "target_date_secondary": "2026-01-01",
            "language": SupportedLanguage.FI.value,
        }

    def test_massahaku_post_creates_each_annual_subtype_and_dispatches(self):
        for subtype in (
            ExcelReportSubtype.ALL.value,
            ExcelReportSubtype.VARHAISKASVATUS.value,
            ExcelReportSubtype.HENKILOSTO.value,
        ):
            with (
                self.subTest(subtype=subtype),
                mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock,
            ):
                with self.captureOnCommitCallbacks(execute=True):
                    response = self._post(self._annual_payload(subtype))
                report = Z8_ExcelReport.objects.get(report_subtype=subtype)

            self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
            self.assertEqual(report.target_date, datetime.date(2025, 12, 31))
            self.assertEqual(report.target_date_secondary, datetime.date(2026, 1, 1))
            delay_mock.assert_called_once_with(report.id)

    def test_massahaku_post_preserves_annual_specific_fields(self):
        with (
            mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self._post(self._annual_payload())

        report = Z8_ExcelReport.objects.get()
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(report.report_subtype, ExcelReportSubtype.ALL.value)
        self.assertEqual(report.target_date_secondary, datetime.date(2026, 1, 1))
        delay_mock.assert_called_once_with(report.id)

    def test_massahaku_post_allows_extraction_date_before_statistical_date(self):
        payload = self._annual_payload()
        payload["target_date_secondary"] = "2025-01-01"
        with (
            mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self._post(payload)

        report = Z8_ExcelReport.objects.get()
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(report.target_date, datetime.date(2025, 12, 31))
        self.assertEqual(report.target_date_secondary, datetime.date(2025, 1, 1))
        delay_mock.assert_called_once_with(report.id)

    def test_massahaku_post_rejects_annual_fields_for_non_annual_reports(self):
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post(
                {
                    "report_type": ExcelReportType.VAKATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                    "target_date_secondary": "2026-01-01",
                    "report_subtype": ExcelReportSubtype.ALL.value,
                    "language": SupportedLanguage.FI.value,
                }
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("report_subtype", response.data)
        self.assertIn("target_date_secondary", response.data)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_invalid_annual_dates_and_missing_subtype(self):
        invalid_payloads = (
            ({"report_subtype": None}, "report_subtype"),
            ({"target_date_secondary": None}, "target_date_secondary"),
            ({"target_date": "2025-12-30"}, "target_date"),
            ({"target_date": "2019-12-31"}, "target_date"),
            ({"target_date_secondary": "2999-01-01"}, "target_date_secondary"),
        )
        for overrides, error_field in invalid_payloads:
            with (
                self.subTest(overrides=overrides),
                mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock,
            ):
                payload = self._annual_payload()
                payload.update(overrides)
                response = self._post(payload)

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn(error_field, response.data)
            self.assertFalse(Z8_ExcelReport.objects.exists())
            self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_unsupported_annual_subtype_and_toimipaikka_scope(self):
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post({**self._annual_payload(), "report_subtype": "UNSUPPORTED"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("report_subtype", response.data)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post(
                {
                    **self._annual_payload(),
                    "toimipaikka_oid": self.organization.toimipaikat.first().organisaatio_oid,
                }
            )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("toimipaikka_oid", response.data)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_creates_pending_report_and_dispatches_after_commit(self):
        with (
            mock.patch("varda.viewsets_reporting.make_random_password", return_value="DeterministicPass1"),
            mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock,
        ):
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                response = self._post(
                    {
                        "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
                        "target_date": "2026-08-10",
                        "language": SupportedLanguage.FI.value,
                    }
                )
            report = Z8_ExcelReport.objects.get()
            self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
            self.assertEqual(report.user, self.user)
            self.assertEqual(report.organisaatio, self.organization)
            self.assertIsNone(report.toimipaikka)
            self.assertEqual(report.status, ReportStatus.PENDING.value)
            self.assertNotEqual(report.password, "DeterministicPass1")
            self.assertEqual(response.data["status"], "pending")
            self.assertEqual(
                set(response.data),
                {"id", "status", "report_type", "target_date", "toimipaikka_oid", "language", "password", "file_url"},
            )
            self.assertIsNone(response.data["password"])
            self.assertIsNone(response.data["file_url"])
            self.assertFalse(delay_mock.called)
            self.assertEqual(len(callbacks), 1)
            callbacks[0]()
            delay_mock.assert_called_once_with(report.id)

    def test_massahaku_service_user_can_create_each_puutteelliset_report(self):
        report_types = (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        )
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay"):
            for report_type in report_types:
                with self.subTest(report_type=report_type):
                    response = self._post(
                        {
                            "report_type": report_type,
                            "target_date": "2026-08-10",
                            "language": SupportedLanguage.FI.value,
                        }
                    )
                    self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
                    self.assertEqual(Z8_ExcelReport.objects.get(id=response.data["id"]).report_type, report_type)

    def test_non_massahaku_user_cannot_create_puutteelliset_reports(self):
        unauthorized_user = User.objects.create_user(username="unauthorized-puutteelliset-user")
        request = self.factory.post(
            "/massahaku/",
            {
                "report_type": ExcelReportType.PUUTTEELLISET_LAPSI.value,
                "target_date": "2026-08-10",
                "language": SupportedLanguage.FI.value,
                "organisaatio_oid": self.organization.organisaatio_oid,
            },
            format="json",
        )
        force_authenticate(request, user=unauthorized_user)
        response = MassahakuExcelReportViewSet.as_view({"post": "create"})(request)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_massahaku_service_user_can_load_each_puutteelliset_report(self):
        report_generators = (
            (ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value, PuutteellisetToimipaikkaReportGenerator),
            (ExcelReportType.PUUTTEELLISET_LAPSI.value, PuutteellisetLapsiReportGenerator),
            (ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value, PuutteellisetTyontekijaReportGenerator),
        )
        for report_type, generator_class in report_generators:
            with self.subTest(report_type=report_type):
                report = self._create_massahaku_report(ReportStatus.PENDING.value)
                report.report_type = report_type
                report.save(update_fields=("report_type",))
                report_data = load_puutteelliset_data(generator_class(report))
                self.assertIn("entries", report_data)
                self.assertIn("excel_rows", report_data)

    def test_massahaku_post_accepts_maaraaikaiset_tyontekijatiedot_report(self):
        response = self._post(
            {
                "report_type": ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
                "target_date": "2026-08-10",
            }
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(
            Z8_ExcelReport.objects.get(id=response.data["id"]).report_type,
            ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
        )

    def test_massahaku_post_is_request_logged(self):
        with (
            mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay"),
            mock.patch("varda.viewsets_reporting.make_random_password", return_value="PlaintextPassword"),
        ):
            response = (
                SetUpTestClient(self.user.username)
                .client()
                .post(
                    "/api/reporting/v1/massahaut/",
                    {
                        "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
                        "target_date": "2026-08-10",
                        "language": SupportedLanguage.FI.value,
                    },
                    format="json",
                )
            )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        request_log = Z6_RequestLog.objects.get(request_url="/api/reporting/v1/massahaut/")
        self.assertEqual(request_log.request_method, "POST")
        self.assertEqual(request_log.response_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(request_log.user, self.user)
        self.assertEqual(request_log.vakajarjestaja, self.organization)
        self.assertNotIn("PlaintextPassword", request_log.request_body)
        self.assertNotIn(Z8_ExcelReport.objects.get().password, request_log.request_body)

    def test_massahaku_post_accepts_toimipaikka_of_service_user_organization(self):
        toimipaikka = self.organization.toimipaikat.first()
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay"):
            response = self._post(
                {
                    "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                    "toimipaikka_oid": toimipaikka.organisaatio_oid,
                }
            )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(Z8_ExcelReport.objects.get().toimipaikka, toimipaikka)
        self.assertEqual(response.data["toimipaikka_oid"], toimipaikka.organisaatio_oid)

    def test_massahaku_post_accepts_vakatiedot_without_admin_scope(self):
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay"):
            response = self._post(
                {
                    "report_type": ExcelReportType.VAKATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                    "admin_user_all_organizations": True,
                }
            )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        report = Z8_ExcelReport.objects.get()
        self.assertFalse(report.admin_user_all_organizations)

    def test_massahaku_vakatiedot_accepts_authorized_organization(self):
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay"):
            response = self._post(
                {
                    "report_type": ExcelReportType.VAKATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                }
            )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(Z8_ExcelReport.objects.get().organisaatio, self.organization)

    def test_massahaku_vakatiedot_rejects_unauthorized_organization(self):
        other_organization = Organisaatio.objects.exclude(id=self.organization.id).first()
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post(
                {
                    "report_type": ExcelReportType.VAKATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                    "organisaatio_oid": other_organization.organisaatio_oid,
                }
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["organisaatio_oid"], ["This field is not allowed."])
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_vakatiedot_rejects_unauthorized_toimipaikka(self):
        other_organization = Organisaatio.objects.exclude(id=self.organization.id).first()
        toimipaikka = other_organization.toimipaikat.first()
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post(
                {
                    "report_type": ExcelReportType.VAKATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                    "toimipaikka_oid": toimipaikka.organisaatio_oid,
                }
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["toimipaikka_oid"][0]["error_code"], ErrorMessages.ER001.value["error_code"])
        self.assertEqual(response.data["toimipaikka_oid"][0]["description"], ErrorMessages.ER001.value["description"])
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_toimipaikka_of_other_organization(self):
        other_organization = Organisaatio.objects.exclude(id=self.organization.id).first()
        toimipaikka = other_organization.toimipaikat.first()
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post(
                {
                    "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
                    "target_date": "2026-08-10",
                    "toimipaikka_oid": toimipaikka.organisaatio_oid,
                }
            )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_explicit_other_organization(self):
        other_organization = Organisaatio.objects.exclude(id=self.organization.id).first()
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post(
                {
                    "report_type": ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value,
                    "target_date": "2026-08-10",
                    "organisaatio_oid": other_organization.organisaatio_oid,
                }
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_other_excel_report_type(self):
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post({"report_type": ExcelReportType.VUOSIRAPORTTI.value, "target_date": "2026-08-10"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_requires_target_date(self):
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post({"report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_ambiguous_service_user_organizations(self):
        second_organization = Organisaatio.objects.exclude(id=self.organization.id).first()
        self.user.groups.add(Group.objects.get_or_create(name=f"{self.group_prefix}{second_organization.organisaatio_oid}")[0])
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post({"report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value, "target_date": "2026-08-10"})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_post_rejects_virkailija(self):
        self.user.additional_cas_user_fields.kayttajatyyppi = "VIRKAILIJA"
        self.user.additional_cas_user_fields.save()
        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock:
            response = self._post({"report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value, "target_date": "2026-08-10"})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Z8_ExcelReport.objects.exists())
        self.assertFalse(delay_mock.called)

    def test_massahaku_public_post_route_creates_report(self):
        client = SetUpTestClient(self.user.username).client()
        with (
            mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay") as delay_mock,
            mock.patch("varda.viewsets_reporting.make_random_password", return_value="DeterministicPass1"),
        ):
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                response = client.post(
                    "/api/reporting/v1/massahaut/",
                    {
                        "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
                        "target_date": "2026-08-10",
                        "language": SupportedLanguage.FI.value,
                    },
                    format="json",
                )
            report = Z8_ExcelReport.objects.get()
            self.assertFalse(delay_mock.called)
            callbacks[0]()
            delay_mock.assert_called_once_with(report.id)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["status"], "pending")
        self.assertIsNone(response.data["password"])
        self.assertIsNone(response.data["file_url"])
        self.assertEqual(report.user, self.user)
        self.assertEqual(len(callbacks), 1)

    def test_massahaku_collection_lists_only_owned_reports_newest_first(self):
        older = self._create_massahaku_report(ReportStatus.PENDING.value)
        newer = self._create_massahaku_report(ReportStatus.FAILED.value)
        other_user = User.objects.create_user(username="massahaku-list-other-user")
        other_report = self._create_massahaku_report(ReportStatus.FINISHED.value, user=other_user)

        response = SetUpTestClient(self.user.username).client().get("/api/reporting/v1/massahaut/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data["results"]], [newer.id, older.id])
        self.assertNotIn(other_report.id, [item["id"] for item in response.data["results"]])
        self.assertNotIn("password", response.data["results"][0])
        self.assertNotIn("file_url", response.data["results"][0])

    def test_massahaku_admin_post_requires_and_uses_organization(self):
        admin = User.objects.create_superuser(username="massahaku-admin", email="admin@example.com", password="pass")
        request = self.factory.post(
            "/massahaku/",
            {
                "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
                "target_date": "2026-08-10",
                "organisaatio_oid": self.organization.organisaatio_oid,
            },
            format="json",
        )
        force_authenticate(request, user=admin)

        with mock.patch("varda.viewsets_reporting.create_mass_excel_report_task.delay"):
            response = MassahakuExcelReportViewSet.as_view({"post": "create"})(request)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(Z8_ExcelReport.objects.get().organisaatio, self.organization)

    def test_massahaku_admin_post_requires_organization(self):
        admin = User.objects.create_superuser(username="massahaku-admin-missing-org", email="admin@example.com", password="pass")
        request = self.factory.post(
            "/massahaku/",
            {"report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value, "target_date": "2026-08-10"},
            format="json",
        )
        force_authenticate(request, user=admin)

        response = MassahakuExcelReportViewSet.as_view({"post": "create"})(request)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Z8_ExcelReport.objects.exists())

    def test_massahaku_anonymous_requests_are_rejected_without_server_errors(self):
        paths_and_methods = (
            ("/api/reporting/v1/massahaut/", "get"),
            ("/api/reporting/v1/massahaut/", "post"),
            ("/api/reporting/v1/massahaut/999999/", "get"),
            ("/api/reporting/v1/massahaut/999999/file/", "get"),
            ("/api/reporting/v1/massahaut/999999/json/", "get"),
        )
        for path, method in paths_and_methods:
            with self.subTest(path=path, method=method):
                response = getattr(self.client, method)(path, data={}, content_type="application/json")
                self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))
                self.assertNotIn(b"Traceback", response.content)
                self.assertNotIn(b"AnonymousUser", response.content)

    def test_massahaku_authenticated_unsupported_methods_are_rejected(self):
        report = self._create_massahaku_report(ReportStatus.PENDING.value)
        paths = (
            "/api/reporting/v1/massahaut/",
            f"/api/reporting/v1/massahaut/{report.id}/",
            f"/api/reporting/v1/massahaut/{report.id}/file/",
        )
        self.client.force_login(self.user)
        for path in paths:
            for method in ("put", "patch", "delete"):
                with self.subTest(path=path, method=method):
                    response = getattr(self.client, method)(path, data={}, content_type="application/json")
                    self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
                    self.assertNotIn(b"Traceback", response.content)

    def test_massahaku_authenticated_missing_report_returns_not_found(self):
        self.client.force_login(self.user)
        for path in (
            "/api/reporting/v1/massahaut/999999/",
            "/api/reporting/v1/massahaut/999999/file/",
            "/api/reporting/v1/massahaut/999999/json/",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
                self.assertNotIn(b"Traceback", response.content)
        self.assertFalse(Z5_AuditLog.objects.filter(user=self.user).exists())

    def _create_massahaku_report(self, status_value, user=None, **kwargs):
        return Z8_ExcelReport.objects.create(
            password=encrypt_string("MassReportPass1!"),
            status=status_value,
            report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            target_date=datetime.date(2026, 8, 10),
            language=SupportedLanguage.FI.value,
            organisaatio=self.organization,
            user=user or self.user,
            **kwargs,
        )

    def test_massahaku_owner_can_retrieve_pending_report(self):
        report = self._create_massahaku_report(ReportStatus.PENDING.value)
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(response.data),
            {"id", "status", "report_type", "target_date", "toimipaikka_oid", "language", "password", "file_url"},
        )
        self.assertEqual(response.data["id"], report.id)
        self.assertEqual(response.data["status"], "pending")
        self.assertEqual(response.data["report_type"], report.report_type)
        self.assertEqual(response.data["target_date"], "2026-08-10")
        self.assertIsNone(response.data["toimipaikka_oid"])
        self.assertEqual(response.data["language"], report.language)
        self.assertIsNone(response.data["password"])
        self.assertIsNone(response.data["file_url"])
        for field in ("filename", "s3_object_path", "user"):
            self.assertNotIn(field, response.data)

    def test_massahaku_retrieve_maps_creating_to_running(self):
        report = self._create_massahaku_report(ReportStatus.CREATING.value)
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "running")
        self.assertIsNone(response.data["password"])
        self.assertIsNone(response.data["file_url"])

    def test_massahaku_retrieve_is_audit_logged(self):
        report = self._create_massahaku_report(ReportStatus.PENDING.value)
        path = f"/api/reporting/v1/massahaut/{report.id}/"

        response = SetUpTestClient(self.user.username).client().get(path)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        audit_logs = Z5_AuditLog.objects.filter(user=self.user, successful_get_request_path=path)
        self.assertEqual(audit_logs.count(), 1)

    def test_massahaku_retrieve_maps_finished_to_complete_without_download_data(self):
        report = self._create_massahaku_report(
            ReportStatus.FINISHED.value,
            filename="report.xlsx",
            s3_object_path="reports/report.xlsx",
        )
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "complete")
        self.assertEqual(response.data["password"], "MassReportPass1!")
        self.assertEqual(response.data["file_url"], f"http://testserver/api/reporting/v1/massahaut/{report.id}/file/")
        for field in ("filename", "s3_object_path", "user"):
            self.assertNotIn(field, response.data)

    def test_massahaku_retrieve_maps_failed_to_failed(self):
        report = self._create_massahaku_report(ReportStatus.FAILED.value)
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "failed")
        self.assertIsNone(response.data["password"])
        self.assertIsNone(response.data["file_url"])

    def test_massahaku_json_returns_tyontekijatiedot_report_data(self):
        json_data = {
            "raportti": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            "schema_version": 1,
            "tyontekijat": [],
        }
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        with (
            mock.patch("varda.viewsets_reporting.read_tyontekijatiedot_json", return_value=json_data) as read_mock,
            mock.patch(
                "varda.viewsets_reporting.read_tyontekijatiedot_json_access",
                return_value=[(1, "1.2.246.562.10.1")],
            ),
        ):
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), json_data)
        read_mock.assert_called_once_with(report)
        path = f"/api/reporting/v1/massahaut/{report.id}/json/"
        audit_log = Z5_AuditLog.objects.get(user=self.user, successful_get_request_path=path)
        self.assertEqual(audit_log.successful_get_request_path, path)
        data_access_log = Z12_DataAccessLog.objects.get(user=self.user)
        self.assertEqual(data_access_log.henkilo_id, 1)
        self.assertEqual(data_access_log.henkilo_oid, "1.2.246.562.10.1")
        self.assertEqual(data_access_log.access_type, DataAccessType.JSON.value)

    def test_massahaku_json_returns_toimipaikat_report_data(self):
        json_data = {
            "raportti": ExcelReportType.TOIMIPAIKAT_VOIMASSA.value,
            "schema_version": 1,
            "toimipaikat": [{"id": 1, "nimi": "Toimipaikka", "painotukset": []}],
        }
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        report.report_type = ExcelReportType.TOIMIPAIKAT_VOIMASSA.value
        report.save(update_fields=["report_type"])
        with mock.patch("varda.viewsets_reporting.read_toimipaikat_json", return_value=json_data) as read_mock:
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), json_data)
        read_mock.assert_called_once_with(report)
        self.assertTrue(
            Z5_AuditLog.objects.filter(
                user=self.user, successful_get_request_path=f"/api/reporting/v1/massahaut/{report.id}/json/"
            ).exists()
        )

    def test_massahaku_json_returns_maksutieto_puuttuu_lapsi_and_logs_access(self):
        json_data = {
            "raportti": ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value,
            "schema_version": 1,
            "lapset": [{"lapsi_id": 1, "oppijanumero": "1.2.3", "hetu": None}],
        }
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        report.report_type = ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value
        report.save(update_fields=["report_type"])
        with (
            mock.patch("varda.viewsets_reporting.read_maksutieto_puuttuu_json", return_value=json_data) as read_mock,
            mock.patch(
                "varda.viewsets_reporting.read_maksutieto_puuttuu_json_access",
                return_value=[(1, "1.2.3")],
            ),
        ):
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), json_data)
        read_mock.assert_called_once_with(report)
        data_access_log = Z12_DataAccessLog.objects.get(user=self.user)
        self.assertEqual(data_access_log.henkilo_id, 1)
        self.assertEqual(data_access_log.henkilo_oid, "1.2.3")
        self.assertEqual(data_access_log.organisaatio_id, report.organisaatio_id)
        self.assertEqual(data_access_log.access_type, DataAccessType.JSON.value)

    def test_puutteelliset_json_get_has_report_specific_payload_and_access_scope(self):
        report_payloads = (
            (
                ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
                {
                    "raportti": ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
                    "schema_version": 1,
                    "puutteelliset_toimipaikat": [],
                },
                [],
            ),
            (
                ExcelReportType.PUUTTEELLISET_LAPSI.value,
                {"raportti": ExcelReportType.PUUTTEELLISET_LAPSI.value, "schema_version": 1, "puutteelliset_lapset": []},
                [(10, "1.2.246.562.10.10")],
            ),
            (
                ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
                {
                    "raportti": ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
                    "schema_version": 1,
                    "puutteelliset_tyontekijat": [],
                },
                [(20, "1.2.246.562.10.20")],
            ),
        )
        for report_type, json_data, access_data in report_payloads:
            with self.subTest(report_type=report_type):
                report = self._create_massahaku_report(ReportStatus.FINISHED.value)
                report.report_type = report_type
                report.save(update_fields=["report_type"])
                with (
                    mock.patch("varda.viewsets_reporting.read_puutteelliset_json", return_value=json_data),
                    mock.patch("varda.viewsets_reporting.read_puutteelliset_json_access", return_value=access_data),
                ):
                    response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.json(), json_data)
                logs = Z12_DataAccessLog.objects.filter(user=self.user, access_type=DataAccessType.JSON.value)
                self.assertEqual(
                    list(logs.values_list("henkilo_id", "henkilo_oid")),
                    access_data,
                )
                Z12_DataAccessLog.objects.filter(user=self.user).delete()

    def test_puutteelliset_json_get_rejects_pending_and_non_owner_for_each_type(self):
        other_user = User.objects.create_user(username="other-puutteelliset-user")
        for report_type in (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        ):
            with self.subTest(report_type=report_type):
                pending = self._create_massahaku_report(ReportStatus.PENDING.value)
                pending.report_type = report_type
                pending.save(update_fields=["report_type"])
                self.assertEqual(
                    SetUpTestClient(self.user.username)
                    .client()
                    .get(f"/api/reporting/v1/massahaut/{pending.id}/json/")
                    .status_code,
                    status.HTTP_409_CONFLICT,
                )
                finished = self._create_massahaku_report(ReportStatus.FINISHED.value, user=other_user)
                finished.report_type = report_type
                finished.save(update_fields=["report_type"])
                self.assertEqual(
                    SetUpTestClient(self.user.username)
                    .client()
                    .get(f"/api/reporting/v1/massahaut/{finished.id}/json/")
                    .status_code,
                    status.HTTP_404_NOT_FOUND,
                )

    def test_massahaku_json_toimipaikat_is_not_visible_to_other_user(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        report.report_type = ExcelReportType.TOIMIPAIKAT_VOIMASSA.value
        report.save(update_fields=["report_type"])
        other_user = User.objects.create_user(username="other-location-report-user")

        response = SetUpTestClient(other_user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_massahaku_report_and_json_are_not_visible_across_organizations(self):
        other_organization = Organisaatio.objects.exclude(pk=self.organization.pk).first()
        other_user = User.objects.create_user(username="other-organization-report-user")
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, user=other_user)
        report.organisaatio = other_organization
        report.report_type = ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value
        report.save(update_fields=["organisaatio", "report_type"])

        client = SetUpTestClient(self.user.username).client()
        self.assertEqual(
            client.get(f"/api/reporting/v1/massahaut/{report.id}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            client.get(f"/api/reporting/v1/massahaut/{report.id}/json/").status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_massahaku_json_returns_persisted_maaraaikaiset_report_data(self):
        json_data = {
            "raportti": ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
            "schema_version": 1,
            "tyontekijat": [],
        }
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        report.report_type = ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value
        report.save(update_fields=["report_type"])
        with (
            mock.patch(
                "varda.viewsets_reporting.read_tyontekijatiedot_json",
                return_value=json_data,
            ) as read_mock,
            mock.patch(
                "varda.viewsets_reporting.read_tyontekijatiedot_json_access",
                return_value=[(1, "1.2.246.562.10.1")],
            ),
        ):
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), json_data)
        read_mock.assert_called_once_with(report)
        self.assertTrue(Z5_AuditLog.objects.filter(user=self.user).exists())
        data_access_log = Z12_DataAccessLog.objects.get(user=self.user)
        self.assertEqual(data_access_log.organisaatio_id, report.organisaatio_id)
        self.assertEqual(data_access_log.access_type, DataAccessType.JSON.value)

    def test_massahaku_json_uses_report_organization_for_data_access_logs(self):
        other_organization = Organisaatio.objects.exclude(pk=self.organization.pk).first()
        self.assertIsNotNone(other_organization)
        other_group, _ = Group.objects.get_or_create(
            name=f"{Z4_CasKayttoOikeudet.TALLENTAJA}_{other_organization.organisaatio_oid}"
        )
        self.user.groups.add(other_group)
        self.assertEqual(
            set(get_related_organisaatio_for_user(self.user).values_list("pk", flat=True)),
            {self.organization.pk, other_organization.pk},
        )
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        access_data = [(1, "1.2.246.562.10.1"), (2, "1.2.246.562.10.2")]
        with (
            mock.patch("varda.viewsets_reporting.read_tyontekijatiedot_json", return_value={"tyontekijat": []}),
            mock.patch("varda.viewsets_reporting.read_tyontekijatiedot_json_access", return_value=access_data),
        ):
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data_access_logs = Z12_DataAccessLog.objects.filter(user=self.user).order_by("henkilo_id")
        self.assertEqual(data_access_logs.count(), len(access_data))
        self.assertEqual(list(data_access_logs.values_list("henkilo_id", flat=True)), [1, 2])
        self.assertTrue(all(log.organisaatio_id == report.organisaatio_id for log in data_access_logs))
        self.assertTrue(all(log.access_type == DataAccessType.JSON.value for log in data_access_logs))

    def test_massahaku_json_rejects_unsupported_report_type(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        report.report_type = "UNSUPPORTED"
        report.save(update_fields=["report_type"])

        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "REPORT_TYPE_NOT_SUPPORTED")

    def test_massahaku_json_rejects_unfinished_report(self):
        report = self._create_massahaku_report(ReportStatus.PENDING.value)

        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "REPORT_NOT_READY")

    def test_massahaku_json_returns_persisted_snapshot_round_trip(self):
        json_data = {
            "raportti": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            "schema_version": 1,
            "tyontekijat": [
                {
                    "oppijanumero": "1.2.246.562.24.10000921949",
                    "etunimet": "Ritva",
                    "sukunimi": "Aaltio",
                    "hetu": "090593-6006",
                    "sahkopostiosoite": "ritva@example.com",
                    "turvakielto": False,
                    "tyontekija_id": 46371,
                    "lahdejarjestelma": {"koodi": "20", "nimi": "Mepco Public"},
                    "palvelussuhteet": [
                        {
                            "id": 884240,
                            "tunniste": None,
                            "palvelussuhteen_tyyppi": {"koodi": "1", "nimi": "Toistaiseksi voimassaoleva"},
                            "tyoajan_tyyppi": {"koodi": "1", "nimi": "Kokoaikainen"},
                            "tutkinto": {"koodi": "381241", "nimi": "Kasvatus- ja ohjausalan perustutkinto"},
                            "viikkotyoaika": 13.0,
                            "alkamis_pvm": "2023-08-22",
                            "paattymis_pvm": "2026-12-31",
                            "tyoskentelypaikat": [
                                {
                                    "id": 1541802,
                                    "tunniste": None,
                                    "kiertava": False,
                                    "toimipaikka": {
                                        "nimi": "DH Elka",
                                        "oid": "1.2.246.562.10.45694690657",
                                        "id": 4492,
                                    },
                                    "tehtavanimike": {"koodi": "84724", "nimi": "Varhaiskasvatuksen lastenhoitaja"},
                                    "kelpoisuus": False,
                                    "alkamis_pvm": "2023-10-19",
                                    "paattymis_pvm": "2026-12-31",
                                }
                            ],
                            "poissaolot": [
                                {
                                    "id": 1867217,
                                    "tunniste": "1867217",
                                    "alkamis_pvm": "2023-08-29",
                                    "paattymis_pvm": "2025-11-17",
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(EXCEL_PATH=f"{temp_dir}/", PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=False),
        ):
            store_tyontekijatiedot_json(report, json_data, {(1, "1.2.246.562.24.10000921949")})
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), json_data)

    def test_massahaku_json_returns_the_same_stored_snapshot_on_repeated_requests(self):
        json_data = {
            "raportti": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            "schema_version": 1,
            "tyontekijat": [{"tyontekija_id": 1}],
        }
        report = self._create_massahaku_report(ReportStatus.FINISHED.value)
        client = SetUpTestClient(self.user.username).client()

        with (
            mock.patch("varda.viewsets_reporting.read_tyontekijatiedot_json", return_value=json_data) as read_mock,
            mock.patch(
                "varda.viewsets_reporting.read_tyontekijatiedot_json_access",
                return_value=[(1, "1.2.246.562.10.1")],
            ),
        ):
            first_response = client.get(f"/api/reporting/v1/massahaut/{report.id}/json/")
            second_response = client.get(f"/api/reporting/v1/massahaut/{report.id}/json/")

        self.assertEqual(first_response.json(), second_response.json())
        self.assertEqual(first_response.json()["tyontekijat"][0]["tyontekija_id"], 1)
        self.assertEqual(read_mock.call_count, 2)
        self.assertEqual(Z5_AuditLog.objects.filter(user=self.user).count(), 2)
        self.assertEqual(Z12_DataAccessLog.objects.filter(user=self.user).count(), 2)

    def test_data_access_log_bulk_creates_one_record_per_person(self):
        organization_queryset = mock.MagicMock()
        organization_queryset.count.return_value = 1
        organization_queryset.first.return_value = self.organization
        with (
            mock.patch("varda.request_logging.get_related_organisaatio_for_user", return_value=organization_queryset),
            mock.patch("varda.request_logging.Z12_DataAccessLog.objects.bulk_create") as bulk_create,
        ):
            save_data_access_log(
                self.user,
                DataAccessType.JSON.value,
                henkilo_id_oid_list=[(1, "1.2.246.562.10.1"), (2, "1.2.246.562.10.2")],
            )

        bulk_create.assert_called_once_with(mock.ANY, batch_size=1000)
        self.assertEqual(len(bulk_create.call_args.args[0]), 2)
        self.assertEqual(
            [(item.henkilo_id, item.henkilo_oid) for item in bulk_create.call_args.args[0]],
            [(1, "1.2.246.562.10.1"), (2, "1.2.246.562.10.2")],
        )

    def test_massahaku_json_schema_uses_massahaku_serializer_components(self):
        request = Request(self.factory.get("/api/julkinen/v1/swagger/"))
        schema = PublicSchemaGenerator(
            info=openapi.Info(title="VARDA REST API", default_version="v1"),
            url="http://testserver/api/",
        ).get_schema(request=request, public=True)

        json_path = next(path for path in schema.paths if "massahaut/{id}/json" in path)
        json_path = schema.paths[json_path]
        response_schema = json_path["get"].responses["200"].schema
        self.assertNotIn("206", json_path["get"].responses)
        definitions = schema.definitions

        self.assertEqual(response_schema.ref, "#/definitions/ReadOnlyMassahakuJsonReportSerializer")
        for definition_name in (
            "ReadOnlyMassahakuTyontekijaSerializer",
            "ReadOnlyMassahakuPalvelussuhdeSerializer",
            "ReadOnlyMassahakuTyoskentelypaikkaSerializer",
            "ReadOnlyMassahakuPoissaoloSerializer",
            "ReadOnlyMassahakuTyoskentelypaikkaToimipaikkaSerializer",
            "ReadOnlyMassahakuKoodiarvoSerializer",
            "ReadOnlyMassahakuMaksutietoPuuttuuLapsiSerializer",
        ):
            self.assertIn(definition_name, definitions)

    def test_public_swagger_endpoint_documents_massahaku_json_without_unresolved_references(self):
        response = self.client.get("/api/julkinen/v1/swagger/", HTTP_ACCEPT="application/json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        schema = response.json()
        json_path = next(path for path in schema["paths"] if "massahaut/{id}/json" in path)
        operation = schema["paths"][json_path]["get"]
        self.assertEqual(set(operation["responses"]), {"200"})

        response_schema = operation["responses"]["200"]["schema"]
        response_definition = response_schema["$ref"].rsplit("/", 1)[-1]
        self.assertIn(response_definition, schema["definitions"])
        response_properties = schema["definitions"][response_definition]["properties"]
        self.assertIn("tyontekijat", response_properties)
        self.assertIn("toimipaikat", response_properties)
        self.assertIn("lapset", response_properties)
        lapset_definition = response_properties["lapset"]["items"]["$ref"].rsplit("/", 1)[-1]
        self.assertEqual(lapset_definition, "ReadOnlyMassahakuMaksutietoPuuttuuLapsiSerializer")
        self.assertIn(lapset_definition, schema["definitions"])
        self.assertEqual(
            set(schema["definitions"][lapset_definition]["properties"]),
            {
                "vakatoimija_nimi",
                "oppijanumero",
                "etunimet",
                "sukunimi",
                "hetu",
                "lapsi_id",
                "voimassa_olevien_huoltajuussuhteiden_maara",
            },
        )

        def assert_references_exist(value):
            if isinstance(value, dict):
                if "$ref" in value:
                    self.assertIn(value["$ref"].rsplit("/", 1)[-1], schema["definitions"])
                for nested_value in value.values():
                    assert_references_exist(nested_value)
            elif isinstance(value, list):
                for nested_value in value:
                    assert_references_exist(nested_value)

        assert_references_exist(schema["paths"])
        assert_references_exist(schema["definitions"])

    def test_massahaku_file_rejects_pending_report(self):
        report = self._create_massahaku_report(ReportStatus.PENDING.value)
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "REPORT_NOT_READY")

    def test_massahaku_file_rejects_creating_report(self):
        report = self._create_massahaku_report(ReportStatus.CREATING.value)
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "REPORT_NOT_READY")

    def test_massahaku_file_rejects_failed_report(self):
        report = self._create_massahaku_report(ReportStatus.FAILED.value)
        response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "REPORT_NOT_READY")

    def test_massahaku_file_rejects_other_service_user(self):
        other_user = User.objects.create_user(username="massahaku-file-other-service-user")
        Z3_AdditionalCasUserFields.objects.create(user=other_user, kayttajatyyppi="PALVELU")
        other_user.groups.add(self.group)
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, filename="report.xlsx", s3_object_path="reports/")
        with mock.patch("varda.viewsets_reporting.S3Client") as s3_client:
            response = SetUpTestClient(other_user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        s3_client.assert_not_called()

    @override_settings(PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, S3_EXCEL_REPORTS="excel-reports")
    def test_massahaku_file_redirects_to_presigned_s3_url(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, filename="report.xlsx", s3_object_path="reports/")
        with mock.patch("varda.viewsets_reporting.S3Client") as client_class:
            client_class.return_value.create_presigned_url.return_value = "https://example.invalid/fresh-download"
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertEqual(response["Location"], "https://example.invalid/fresh-download")
        client_class.assert_called_once_with("dev-excel-reports")
        client_class.return_value.create_presigned_url.assert_called_once_with("reports/report.xlsx", expiration=3600)

    @override_settings(PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, S3_EXCEL_REPORTS="excel-reports")
    def test_massahaku_cloud_file_access_is_audit_logged(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, filename="report.xlsx", s3_object_path="reports/")
        path = f"/api/reporting/v1/massahaut/{report.id}/file/"
        with mock.patch("varda.viewsets_reporting.S3Client") as client_class:
            client_class.return_value.create_presigned_url.return_value = "https://example.invalid/fresh-download"
            response = SetUpTestClient(self.user.username).client().get(path)

        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertEqual(Z5_AuditLog.objects.filter(user=self.user, successful_get_request_path=path).count(), 1)

    @override_settings(PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, S3_EXCEL_REPORTS="excel-reports")
    def test_massahaku_file_generates_presigned_url_on_each_request(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, filename="report.xlsx", s3_object_path="reports/")
        with mock.patch("varda.viewsets_reporting.S3Client") as client_class:
            client_class.return_value.create_presigned_url.side_effect = [
                "https://example.invalid/first",
                "https://example.invalid/second",
            ]
            client = SetUpTestClient(self.user.username).client()
            first_response = client.get(f"/api/reporting/v1/massahaut/{report.id}/file/")
            second_response = client.get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(first_response["Location"], "https://example.invalid/first")
        self.assertEqual(second_response["Location"], "https://example.invalid/second")
        self.assertEqual(client_class.return_value.create_presigned_url.call_count, 2)

    @override_settings(PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, S3_EXCEL_REPORTS="excel-reports")
    def test_massahaku_file_returns_503_when_presigned_url_fails(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, filename="report.xlsx", s3_object_path="reports/")
        with mock.patch("varda.viewsets_reporting.S3Client") as client_class:
            client_class.return_value.create_presigned_url.side_effect = RuntimeError("S3 unavailable")
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data["detail"], "REPORT_FILE_UNAVAILABLE")

    def test_massahaku_failed_file_delivery_is_not_audit_logged(self):
        report = self._create_massahaku_report(ReportStatus.PENDING.value)
        path = f"/api/reporting/v1/massahaut/{report.id}/file/"

        response = SetUpTestClient(self.user.username).client().get(path)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Z5_AuditLog.objects.filter(user=self.user, successful_get_request_path=path).count(), 0)

    @override_settings(PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=False, S3_EXCEL_REPORTS="excel-reports")
    def test_massahaku_file_returns_503_when_presigned_url_is_empty(self):
        report = self._create_massahaku_report(ReportStatus.FINISHED.value, filename="report.xlsx", s3_object_path="reports/")
        with mock.patch("varda.viewsets_reporting.S3Client") as client_class:
            client_class.return_value.create_presigned_url.return_value = ""
            response = SetUpTestClient(self.user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/file/")
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data["detail"], "REPORT_FILE_UNAVAILABLE")

    def test_massahaku_other_service_user_cannot_retrieve_report(self):
        other_user = User.objects.create_user(username="massahaku-other-service-user")
        Z3_AdditionalCasUserFields.objects.create(user=other_user, kayttajatyyppi="PALVELU")
        other_user.groups.add(self.group)
        report = self._create_massahaku_report(ReportStatus.PENDING.value)

        response = SetUpTestClient(other_user.username).client().get(f"/api/reporting/v1/massahaut/{report.id}/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_massahaku_retrieve_uses_default_database(self):
        request = self.factory.get("/api/reporting/v1/massahaut/1/")
        force_authenticate(request, user=self.user)
        request.user = self.user
        view = MassahakuExcelReportViewSet()
        view.request = request
        queryset = mock.Mock()
        queryset.filter.return_value = queryset
        with mock.patch("varda.viewsets_reporting.Z8_ExcelReport.objects.using", return_value=queryset) as using_mock:
            self.assertIs(view.get_queryset(), queryset)
        using_mock.assert_called_once_with(DEFAULT_DB_ALIAS)


class ExcelReportCreationTests(TestCase):
    fixtures = ["fixture_basics"]

    def test_excel_report_post_creates_pending_report_and_dispatches_after_commit(self):
        client = SetUpTestClient("tester2").client()
        user = User.objects.get(username="tester2")
        report_viewer_prefix = f"{Z4_CasKayttoOikeudet.RAPORTTIEN_KATSELIJA}_"
        report_viewer_group = user.groups.get(name__startswith=report_viewer_prefix)
        organisaatio_oid = report_viewer_group.name.removeprefix(report_viewer_prefix)
        organisaatio = Organisaatio.objects.get(organisaatio_oid=organisaatio_oid)
        plaintext_password = "MassReportPass1!"
        existing_report_ids = set(Z8_ExcelReport.objects.values_list("id", flat=True))
        request_data = {
            "report_type": ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            "target_date": "2026-08-10",
            "language": SupportedLanguage.FI.value,
            "organisaatio_oid": organisaatio_oid,
            "admin_user_all_organizations": True,
        }

        with (
            mock.patch("varda.viewsets_reporting.make_random_password", return_value=plaintext_password),
            mock.patch("varda.viewsets_reporting.create_excel_report_task.delay") as delay_mock,
        ):
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                response = client.post("/api/reporting/v1/excel-reports/", request_data, format="json")

                assert_status_code(response, status.HTTP_201_CREATED)

            self.assertFalse(delay_mock.called)
            self.assertEqual(len(callbacks), 1)

            created_reports = Z8_ExcelReport.objects.exclude(id__in=existing_report_ids)
            self.assertEqual(created_reports.count(), 1)
            report = created_reports.get()
            self.assertEqual(report.user, user)
            self.assertEqual(report.organisaatio, organisaatio)
            self.assertFalse(report.admin_user_all_organizations)
            self.assertEqual(report.report_type, ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
            self.assertEqual(report.target_date, datetime.date(2026, 8, 10))
            self.assertEqual(report.language, SupportedLanguage.FI.value)
            self.assertEqual(report.status, ReportStatus.PENDING.value)
            self.assertIsNone(report.filename)
            self.assertIsNone(report.s3_object_path)
            self.assertNotEqual(report.password, plaintext_password)
            self.assertTrue(report.password)
            self.assertEqual(decrypt_excel_report_password(report.password, report.id), plaintext_password)

            callbacks[0]()

            delay_mock.assert_called_once_with(report.id)
            response_data = response.json()
            self.assertEqual(response_data["id"], report.id)
            self.assertEqual(response_data["report_type"], ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
            self.assertEqual(response_data["target_date"], "2026-08-10")
            self.assertEqual(response_data["language"], SupportedLanguage.FI.value)
            self.assertEqual(response_data["status"], ReportStatus.PENDING.value)
            self.assertEqual(response_data["organisaatio_oid"], organisaatio_oid)
            self.assertIsNone(response_data["url"])
            self.assertEqual(response_data["password"], plaintext_password)

    def test_excel_report_owner_can_retrieve_pending_report(self):
        owner = User.objects.get(username="tester2")
        report_viewer_prefix = f"{Z4_CasKayttoOikeudet.RAPORTTIEN_KATSELIJA}_"
        report_viewer_group = owner.groups.get(name__startswith=report_viewer_prefix)
        organisaatio_oid = report_viewer_group.name.removeprefix(report_viewer_prefix)
        organisaatio = Organisaatio.objects.get(organisaatio_oid=organisaatio_oid)
        plaintext_password = "MassReportPass1!"
        target_date = datetime.date(2026, 8, 10)
        report = Z8_ExcelReport.objects.create(
            password=encrypt_string(plaintext_password),
            status=ReportStatus.PENDING.value,
            report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            target_date=target_date,
            language=SupportedLanguage.FI.value,
            organisaatio=organisaatio,
            user=owner,
        )

        response = SetUpTestClient("tester2").client().get(f"/api/reporting/v1/excel-reports/{report.id}/")

        assert_status_code(response, status.HTTP_200_OK)
        response_data = response.json()
        self.assertEqual(response_data["id"], report.id)
        self.assertEqual(response_data["report_type"], ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
        self.assertEqual(response_data["target_date"], target_date.isoformat())
        self.assertEqual(response_data["language"], SupportedLanguage.FI.value)
        self.assertEqual(response_data["status"], ReportStatus.PENDING.value)
        self.assertEqual(response_data["organisaatio_oid"], organisaatio_oid)
        self.assertEqual(response_data["password"], plaintext_password)
        self.assertIsNone(response_data["url"])

    def test_excel_report_other_user_cannot_retrieve_report(self):
        owner = User.objects.get(username="tester2")
        report_viewer_prefix = f"{Z4_CasKayttoOikeudet.RAPORTTIEN_KATSELIJA}_"
        report_viewer_group = owner.groups.get(name__startswith=report_viewer_prefix)
        organisaatio_oid = report_viewer_group.name.removeprefix(report_viewer_prefix)
        organisaatio = Organisaatio.objects.get(organisaatio_oid=organisaatio_oid)
        other_user = User.objects.get(username="tester3")
        other_user.groups.add(report_viewer_group)
        report = Z8_ExcelReport.objects.create(
            password=encrypt_string("MassReportPass1!"),
            status=ReportStatus.PENDING.value,
            report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value,
            target_date=datetime.date(2026, 8, 10),
            language=SupportedLanguage.FI.value,
            organisaatio=organisaatio,
            user=owner,
        )

        response = SetUpTestClient(other_user.username).client().get(f"/api/reporting/v1/excel-reports/{report.id}/")

        assert_status_code(response, status.HTTP_404_NOT_FOUND)


class VardaViewsReportingTests(TestCase):
    fixtures = ["fixture_basics"]

    """
    Reporting related view-tests
    """

    def test_reporting_api(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get("/api/reporting/v1/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            json.loads(resp.content),
            {
                "excel-reports": "http://testserver/api/reporting/v1/excel-reports/",
                "massahaut": "http://testserver/api/reporting/v1/massahaut/",
                "tiedonsiirto": "http://testserver/api/reporting/v1/tiedonsiirto/",
                "tiedonsiirto/yhteenveto": "http://testserver/api/reporting/v1/tiedonsiirto/yhteenveto/",
                "tiedonsiirtotilasto": "http://testserver/api/reporting/v1/tiedonsiirtotilasto/",
                "transfer-outage": "http://testserver/api/reporting/v1/transfer-outage/",
                "request-summary": "http://testserver/api/reporting/v1/request-summary/",
                "request-summary/integraatiovirheet": "http://testserver/api/reporting/v1/request-summary/integraatiovirheet/",
            },
        )

    def test_kela_reporting_api(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            json.loads(resp.content),
            {
                "aloittaneet": "http://testserver/api/reporting/v2/kela/etuusmaksatus/aloittaneet/",
                "lopettaneet": "http://testserver/api/reporting/v2/kela/etuusmaksatus/lopettaneet/",
                "maaraaikaiset": "http://testserver/api/reporting/v2/kela/etuusmaksatus/maaraaikaiset/",
                "korjaustiedot": "http://testserver/api/reporting/v2/kela/etuusmaksatus/korjaustiedot/",
                "korjaustiedotpoistetut": "http://testserver/api/reporting/v2/kela/etuusmaksatus/korjaustiedotpoistetut/",
            },
        )

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_get(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}aloittaneet/", **kela_headers)
        self.assertEqual(resp.status_code, 200)

        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}aloittaneet/")
        self.assertEqual(resp.status_code, 403)

        client = SetUpTestClient("tester3").client()
        resp = client.get(f"{kela_base_url}aloittaneet/", **kela_headers)
        self.assertEqual(resp.status_code, 403)

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_luonti_pvm_lte_date_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().date()
        resp = client.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "luonti_pvm_gte", "GE020", "This field must be a datetime string in YYYY-MM-DDTHH:MM:SSZ format."
        )

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_luonti_pvm_filter_too_far(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte=2018-01-01T09:00:00%2B0300", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "luonti_pvm_gte", "GE019", "Time period exceeds allowed timeframe.")

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_luonti_pvm_filter_no_gte(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}aloittaneet/?luonti_pvm_lte=2030-01-01T09:00:00%2B0300", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "luonti_pvm_gte", "GE021", "Both datetime field filters are required.")

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_luonti_pvm_gte_filter_too_far(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte=2018-01-01T09:00:00Z", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "luonti_pvm_gte", "GE019", "Time period exceeds allowed timeframe.")

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_filters_wrong_values(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={now}&luonti_pvm_lte={earlier}", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "luonti_pvm_lte", "GE022", "Greater than date filter value needs to be before less than date filter."
        )

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_luonti_pvm_gte_and_lte_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={earlier}&luonti_pvm_lte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_correct_data(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos_url = _load_base_data_for_kela_success_testing()

        datetime_gte = _get_iso_datetime_now()

        data_vakasuhde = {
            "varhaiskasvatuspaatos": vakapaatos_url,
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-01-05",
            "lahdejarjestelma": "1",
        }

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        existing_count = resp_content["count"]

        resp_vakasuhde = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", data_vakasuhde)
        assert_status_code(resp_vakasuhde, 201)
        vakasuhde = json.loads(resp_vakasuhde.content)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        henkilo = Henkilo.objects.get(henkilo_oid="1.2.246.562.24.7777777777766")
        expected_result = {
            "vakasuhde_id": vakasuhde["id"],
            "kotikunta_koodi": "049",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": decrypt_henkilotunnus(henkilo.henkilotunnus),
            "tietue": "A",
            "vakasuhde_alkamis_pvm": "2021-01-05",
            "vakasuhde_muutos_pvm": vakasuhde["muutos_pvm"],
        }
        self.assertEqual(resp_content["count"], existing_count + 1)
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(expected_result, resp_content["results"])

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_non_applicable_data(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester5 = SetUpTestClient("tester5").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos_public_url, vakapaatos_private_url = _load_base_data_for_kela_error_testing()

        datetime_gte = _get_iso_datetime_now()

        data_vakasuhde_public = {
            "varhaiskasvatuspaatos": vakapaatos_public_url,
            "toimipaikka": "/api/v1/toimipaikat/2/",
            "alkamis_pvm": "2021-01-05",
            "lahdejarjestelma": "1",
        }

        data_vakasuhde_private = {
            "varhaiskasvatuspaatos": vakapaatos_private_url,
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-01-05",
            "lahdejarjestelma": "1",
        }

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        existing_count = resp_content["count"]

        resp_vakasuhde = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", data_vakasuhde_public)
        assert_status_code(resp_vakasuhde, 201)

        resp_vakasuhde = client_tester5.post("/api/v1/varhaiskasvatussuhteet/", data_vakasuhde_private)
        assert_status_code(resp_vakasuhde, 201)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}aloittaneet/?luonti_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(existing_count, resp_content["count"])

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_get(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}lopettaneet/", **kela_headers)
        self.assertEqual(resp.status_code, 200)

        client = SetUpTestClient("tester3").client()
        resp = client.get(f"{kela_base_url}lopettaneet/", **kela_headers)
        self.assertEqual(resp.status_code, 403)

        resp = client.get(f"{kela_base_url}lopettaneet/")
        self.assertEqual(resp.status_code, 403)

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_get_date_filters(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte=2010-01-01", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "muutos_pvm_gte", "GE020", "This field must be a datetime string in YYYY-MM-DDTHH:MM:SSZ format."
        )

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_get_date_gte_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_muutos_pvm_filter_no_gte(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}lopettaneet/?muutos_pvm_lte=2030-01-01T09:00:00%2B0300", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "muutos_pvm_gte", "GE021", "Both datetime field filters are required.")

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_get_correct_date_filters(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={earlier}&muutos_pvm_lte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_filters_wrong_values(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={now}&muutos_pvm_lte={earlier}", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "muutos_pvm_lte", "GE022", "Greater than date filter value needs to be before less than date filter."
        )

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_update(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos3")
        vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatussuhde3")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        # Because korjaustiedot and lopettaneet are both based on changes verify that the added end date here does not
        # appear on korjaustiedot API
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        update_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/2/",
            "alkamis_pvm": "2018-09-05",
            "paattymis_pvm": "2021-06-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/", update_end_date)
        assert_status_code(resp_vakasuhde_update, 200)
        vakasuhde_update = json.loads(resp_vakasuhde_update.content)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        expected_result = {
            "vakasuhde_id": vakasuhde_update["id"],
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "170334-130B",
            "tietue": "L",
            "vakasuhde_paattymis_pvm": "2021-06-10",
            "vakasuhde_muutos_pvm": vakasuhde_update["muutos_pvm"],
        }
        self.assertEqual(resp_content["count"], existing_lopettaneet_count + 1)
        self.assertIn(expected_result, resp_content["results"])

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count)

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_non_applicable_data_update(self):
        client_tester5 = SetUpTestClient("tester5").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 2
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        private_vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="kela_testing_private")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        # Because korjaustiedot and lopettaneet are both based on changes verify that the added end date here does not
        # appear on korjaustiedot API
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        update_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{private_vakasuhde.varhaiskasvatuspaatos_id}/",
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-04-15",
            "paattymis_pvm": "2021-06-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester5.put(f"/api/v1/varhaiskasvatussuhteet/{private_vakasuhde.id}/", update_end_date)
        assert_status_code(resp_vakasuhde_update, 200)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_lopettaneet_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count)

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_same_day_update(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        public_vakapaatos_url = _load_base_data_for_kela_success_testing()

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        resp_kela_api_maaraaikaiset = client_tester_kela.get(
            f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_maaraaikaiset_content = json.loads(resp_kela_api_maaraaikaiset.content)
        existing_maaraaikaiset_count = resp_maaraaikaiset_content["count"]

        # Because korjaustiedot and lopettaneet are both based on changes verify that the added end date here does not
        # appear on korjaustiedot API
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        create_aloittanut = {
            "varhaiskasvatuspaatos": public_vakapaatos_url,
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-09-05",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_create = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", create_aloittanut)
        assert_status_code(resp_vakasuhde_create, 201)

        created_vakasuhde_id = json.loads(resp_vakasuhde_create.content)["id"]

        add_end_date = {
            "varhaiskasvatuspaatos": public_vakapaatos_url,
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-09-05",
            "paattymis_pvm": "2021-11-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{created_vakasuhde_id}/", add_end_date)
        assert_status_code(resp_vakasuhde_update, 200)

        # even though this could be considered as aloittanut + lopettanut it is treated as maaraaikainen since the end
        # date was added the same day . If data transfer is between the operation eg. create morning and add date on evening
        # this will generate a maaraaikainen instead of lopettanut even though an aloittanut has been transfered

        resp_kela_api_maaraaikaiset = client_tester_kela.get(
            f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api_maaraaikaiset.content)
        self.assertEqual(resp_content["count"], existing_maaraaikaiset_count + 1)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_lopettaneet_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count)

    def test_reporting_api_kela_etuusmaksatus_lopettaneet_same_day_add_and_update(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos3")
        vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatussuhde3")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        resp_kela_api_maaraaikaiset = client_tester_kela.get(
            f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_maaraaikaiset_content = json.loads(resp_kela_api_maaraaikaiset.content)
        existing_maaraaikaiset_count = resp_maaraaikaiset_content["count"]

        # Because korjaustiedot and lopettaneet are both based on changes verify that the added end date here does not
        # appear on korjaustiedot API
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        add_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/2/",
            "alkamis_pvm": "2018-09-05",
            "paattymis_pvm": "2021-11-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/", add_end_date)
        assert_status_code(resp_vakasuhde_update, 200)

        resp_kela_api_maaraaikaiset = client_tester_kela.get(
            f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api_maaraaikaiset.content)
        self.assertEqual(resp_content["count"], existing_maaraaikaiset_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_lopettaneet_count + 1)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count)

        alter_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/2/",
            "alkamis_pvm": "2018-09-05",
            "paattymis_pvm": "2021-12-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/", alter_end_date)
        assert_status_code(resp_vakasuhde_update, 200)
        vakasuhde_update = json.loads(resp_vakasuhde_update.content)

        resp_kela_api_maaraaikaiset = client_tester_kela.get(
            f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api_maaraaikaiset.content)
        self.assertEqual(resp_content["count"], existing_maaraaikaiset_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        expected_lopettanut_response = {
            "vakasuhde_id": vakasuhde_update["id"],
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "170334-130B",
            "tietue": "L",
            "vakasuhde_paattymis_pvm": "2021-12-10",
            "vakasuhde_muutos_pvm": vakasuhde_update["muutos_pvm"],
        }
        self.assertEqual(resp_content["count"], existing_lopettaneet_count + 1)
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(
            expected_lopettanut_response, resp_content["results"]
        )

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count)

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_get(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}maaraaikaiset/", **kela_headers)
        self.assertEqual(resp.status_code, 200)

        client = SetUpTestClient("tester3").client()
        resp = client.get(f"{kela_base_url}maaraaikaiset/", **kela_headers)
        self.assertEqual(resp.status_code, 403)

        resp = client.get(f"{kela_base_url}maaraaikaiset/")
        self.assertEqual(resp.status_code, 403)

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_luonti_pvm_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte=2018-01-01T00:00:00Z", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "luonti_pvm_gte", "GE019", "Time period exceeds allowed timeframe.")

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_correct_luonti_pvm_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_luonti_pvm_filter_no_gte(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}maaraaikaiset/?luonti_pvm_lte=2030-01-01T09:00:00%2B0300", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "luonti_pvm_gte", "GE021", "Both datetime field filters are required.")

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_correct_luonti_pvm_dates_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={earlier}&luonti_pvm_lte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_filters_wrong_values(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}maaraaikaiset/?luonti_pvm_gte={now}&luonti_pvm_lte={earlier}", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "luonti_pvm_lte", "GE022", "Greater than date filter value needs to be before less than date filter."
        )

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_correct_data(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos_url = _load_base_data_for_kela_success_testing()

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_maaraaikaiset = client_tester_kela.get(
            f"{kela_base_url}maaraaikaiset/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_maaraaikaiset_content = json.loads(resp_kela_api_maaraaikaiset.content)
        existing_maaraaikaiset_count = resp_maaraaikaiset_content["count"]

        create_vakasuhde = {
            "varhaiskasvatuspaatos": vakapaatos_url,
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-01-05",
            "paattymis_pvm": "2021-06-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", create_vakasuhde)
        assert_status_code(resp_vakasuhde, 201)
        vakasuhde = json.loads(resp_vakasuhde.content)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}maaraaikaiset/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        henkilo = Henkilo.objects.get(henkilo_oid="1.2.246.562.24.7777777777766")
        expected_result = {
            "vakasuhde_id": vakasuhde["id"],
            "kotikunta_koodi": "049",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": decrypt_henkilotunnus(henkilo.henkilotunnus),
            "tietue": "M",
            "vakasuhde_alkamis_pvm": "2021-01-05",
            "vakasuhde_paattymis_pvm": "2021-06-10",
            "vakasuhde_muutos_pvm": vakasuhde["muutos_pvm"],
        }
        self.assertEqual(resp_content["count"], existing_maaraaikaiset_count + 1)
        # Compare live record to history record, allow small deviation in time
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(expected_result, resp_content["results"])

    def test_reporting_api_kela_etuusmaksatus_maaraaikainen_non_applicable_data(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester5 = SetUpTestClient("tester5").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 2
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos_public_url, vakapaatos_private_url = _load_base_data_for_kela_error_testing()

        datetime_gte = _get_iso_datetime_now()

        data_vakasuhde_public = {
            "varhaiskasvatuspaatos": vakapaatos_public_url,
            "toimipaikka": "/api/v1/toimipaikat/2/",
            "alkamis_pvm": "2021-01-05",
            "paattymis_pvm": "2022-02-01",
            "lahdejarjestelma": "1",
        }

        data_vakasuhde_private = {
            "varhaiskasvatuspaatos": vakapaatos_private_url,
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-01-05",
            "paattymis_pvm": "2022-02-01",
            "lahdejarjestelma": "1",
        }

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}maaraaikaiset/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        existing_count = resp_content["count"]

        resp_vakasuhde = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", data_vakasuhde_public)
        assert_status_code(resp_vakasuhde, 201)

        resp_vakasuhde = client_tester5.post("/api/v1/varhaiskasvatussuhteet/", data_vakasuhde_private)
        assert_status_code(resp_vakasuhde, 201)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}maaraaikaiset/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(existing_count, resp_content["count"])

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_get(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedot/", **kela_headers)
        self.assertEqual(resp.status_code, 200)

        client = SetUpTestClient("tester3").client()
        resp = client.get(f"{kela_base_url}korjaustiedot/", **kela_headers)
        self.assertEqual(resp.status_code, 403)

        resp = client.get(f"{kela_base_url}korjaustiedot/")
        self.assertEqual(resp.status_code, 403)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_get_muutos_pvm_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte=2018-01-01T01:00:00%2B00:00", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "muutos_pvm_gte", "GE019", "Time period exceeds allowed timeframe.")

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_correct_muutos_pvm_gte_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_muutos_pvm_filter_no_gte(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_lte=2030-01-01T09:00:00%2B0300", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "muutos_pvm_gte", "GE021", "Both datetime field filters are required.")

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_get_correct_muutos_pvm_filters(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={earlier}?muutos_pvm_lte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_filters_wrong_values(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={now}&muutos_pvm_lte={earlier}", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "muutos_pvm_lte", "GE022", "Greater than date filter value needs to be before less than date filter."
        )

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_add_end_date_alter_start_date(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos3")
        vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatussuhde3")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        # Altering start date and adding end date creates both korjaus and lopettaneet set
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        update_start_and_end_date = {
            "vakasuhde_id": vakasuhde.id,
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/2/",
            "alkamis_pvm": "2018-09-07",
            "paattymis_pvm": "2021-06-10",
            "lahdejarjestelma": "1",
            "vakasuhde_muutos_pvm": vakasuhde.muutos_pvm,
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/", update_start_and_end_date)
        assert_status_code(resp_vakasuhde_update, 200)
        vakasuhde_update = json.loads(resp_vakasuhde_update.content)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_lopettaneet_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_lopettaneet_content["count"], existing_lopettaneet_count + 1)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count + 1)

        # verify that the end date remains 0001-01-01 and alkamis_pvm is updated
        expected_korjaus_result = {
            "vakasuhde_id": vakasuhde_update["id"],
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "170334-130B",
            "tietue": "K",
            "vakasuhde_alkamis_pvm": "2018-09-07",
            "vakasuhde_paattymis_pvm": "0001-01-01",
            "vakasuhde_alkuperainen_alkamis_pvm": "2018-09-05",
            "vakasuhde_alkuperainen_paattymis_pvm": "0001-01-01",
            "vakasuhde_muutos_pvm": vakasuhde_update["muutos_pvm"],
        }

        # verify that the corresponding lopettanut is generated
        expected_lopettaneet_result = {
            "vakasuhde_id": vakasuhde_update["id"],
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "170334-130B",
            "tietue": "L",
            "vakasuhde_paattymis_pvm": "2021-06-10",
            "vakasuhde_muutos_pvm": vakasuhde_update["muutos_pvm"],
        }
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(
            expected_korjaus_result, resp_content["results"]
        )
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(
            expected_lopettaneet_result, resp_lopettaneet_content["results"]
        )

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_alter_start_and_end_date(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos4")
        vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="kela_testing_jm03")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        # Altering start date and adding end date creates both korjaus and lopettaneet set
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        muutos_pvm_gte = _get_iso_datetime_now()

        update_start_and_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-01-07",
            "paattymis_pvm": "2022-01-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/", update_start_and_end_date)
        assert_status_code(resp_vakasuhde_update, 200)
        vakasuhde_update = json.loads(resp_vakasuhde_update.content)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/", **kela_headers)
        resp_lopettaneet_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_lopettaneet_content["count"], existing_lopettaneet_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={muutos_pvm_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count + 1)

        # verify that both dates are updated and previous dates are included
        expected_korjaus_result = {
            "vakasuhde_id": vakasuhde_update["id"],
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "120699-985W",
            "tietue": "K",
            "vakasuhde_alkamis_pvm": "2021-01-07",
            "vakasuhde_paattymis_pvm": "2022-01-10",
            "vakasuhde_alkuperainen_alkamis_pvm": "2021-01-05",
            "vakasuhde_alkuperainen_paattymis_pvm": "2022-01-03",
            "vakasuhde_muutos_pvm": vakasuhde_update["muutos_pvm"],
        }
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(
            expected_korjaus_result, resp_content["results"]
        )

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_alter_end_date(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos4")
        vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="kela_testing_jm03")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        # Altering end date generates a korjaustieto
        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        update_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-01-05",
            "paattymis_pvm": "2022-01-10",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/", update_end_date)
        assert_status_code(resp_vakasuhde_update, 200)
        vakasuhde_update = json.loads(resp_vakasuhde_update.content)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_lopettaneet_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_lopettaneet_content["count"], existing_lopettaneet_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count + 1)

        # verify that the alkamis_pvm remains 0001-01-01 and paattymis_pvm is updated
        expected_korjaus_result = {
            "vakasuhde_id": vakasuhde_update["id"],
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "120699-985W",
            "tietue": "K",
            "vakasuhde_alkamis_pvm": "0001-01-01",
            "vakasuhde_paattymis_pvm": "2022-01-10",
            "vakasuhde_alkuperainen_alkamis_pvm": "0001-01-01",
            "vakasuhde_alkuperainen_paattymis_pvm": "2022-01-03",
            "vakasuhde_muutos_pvm": vakasuhde_update["muutos_pvm"],
        }
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(
            expected_korjaus_result, resp_content["results"]
        )

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_non_applicable_data(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 11
        client_tester5 = SetUpTestClient("tester5").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 2
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        public_vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma="1", tunniste="kela_testing_public_tilapainen")
        public_vakapaatos = Varhaiskasvatuspaatos.objects.get(
            lahdejarjestelma="1", tunniste="testing-varhaiskasvatuspaatos_kela_tilapainen"
        )
        private_vakapaatos = Varhaiskasvatuspaatos.objects.get(
            lahdejarjestelma="1", tunniste="testing-varhaiskasvatuspaatos_kela_private"
        )
        private_vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma="1", tunniste="kela_testing_private")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_lopettaneet = client_tester_kela.get(
            f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_lopettaneet_content = json.loads(resp_kela_api_lopettaneet.content)
        existing_lopettaneet_count = resp_lopettaneet_content["count"]

        resp_kela_api_korjaustiedot = client_tester_kela.get(
            f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_korjaustiedot_content = json.loads(resp_kela_api_korjaustiedot.content)
        existing_korjaustiedot_count = resp_korjaustiedot_content["count"]

        update_public_start_and_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{public_vakapaatos.id}/",
            "toimipaikka": f"/api/v1/toimipaikat/{public_vakasuhde.toimipaikka_id}/",
            "alkamis_pvm": "2021-09-29",
            "paattymis_pvm": "2021-10-01",
            "lahdejarjestelma": "1",
        }

        update_private_start_and_end_date = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{private_vakapaatos.id}/",
            "toimipaikka": f"/api/v1/toimipaikat/{private_vakasuhde.toimipaikka_id}/",
            "alkamis_pvm": "2021-04-18",
            "paattymis_pvm": "2022-05-05",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_update = client_tester2.put(
            f"/api/v1/varhaiskasvatussuhteet/{public_vakasuhde.id}/", update_public_start_and_end_date
        )
        assert_status_code(resp_vakasuhde_update, 200)

        resp_vakasuhde_update = client_tester5.put(
            f"/api/v1/varhaiskasvatussuhteet/{private_vakasuhde.id}/", update_private_start_and_end_date
        )
        assert_status_code(resp_vakasuhde_update, 200)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}lopettaneet/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_lopettaneet_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_lopettaneet_content["count"], existing_lopettaneet_count)

        resp_kela_api = client_tester_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_korjaustiedot_count)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_latest_change(self):
        client_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        client_tester2 = SetUpTestClient("tester2").client()

        datetime_gte = _get_iso_datetime_now()

        assert_status_code(
            client_tester2.patch("/api/v1/varhaiskasvatussuhteet/1:kela_testing_jm03/", {"paattymis_pvm": "2022-12-31"}),
            status.HTTP_200_OK,
        )
        resp = client_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result_list = json.loads(resp.content)["results"]
        self.assertEqual(len(result_list), 1)
        self.assertEqual(result_list[0]["vakasuhde_paattymis_pvm"], "2022-12-31")

        assert_status_code(
            client_tester2.patch("/api/v1/varhaiskasvatussuhteet/1:kela_testing_jm03/", {"paattymis_pvm": "2022-11-30"}),
            status.HTTP_200_OK,
        )
        resp = client_kela.get(f"{kela_base_url}korjaustiedot/?muutos_pvm_gte={datetime_gte}", **kela_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result_list = json.loads(resp.content)["results"]
        self.assertEqual(len(result_list), 1)
        # Latest value is returned
        self.assertEqual(result_list[0]["vakasuhde_paattymis_pvm"], "2022-11-30")

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_get(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/", **kela_headers)
        self.assertEqual(resp.status_code, 200)

        client = SetUpTestClient("tester3").client()
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/", **kela_headers)
        self.assertEqual(resp.status_code, 403)

        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/")
        self.assertEqual(resp.status_code, 403)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_get_incorrect_poisto_pvm_date_format(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte=2018-01-01", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "poisto_pvm_gte", "GE020", "This field must be a datetime string in YYYY-MM-DDTHH:MM:SSZ format."
        )

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_get_incorrect_poisto_pvm(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte=2018-01-01T09:00:00Z", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "poisto_pvm_gte", "GE019", "Time period exceeds allowed timeframe.")

    def test_reporting_api_kela_etuusmaksatus_maaraaikaiset_correct_poisto_pvm_filter(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poisto_pvm_filter_no_gte(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_lte=2030-01-01T09:00:00%2B0300", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(resp, "poisto_pvm_gte", "GE021", "Both datetime field filters are required.")

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_get_correct_poisto_pvm_filters(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={earlier}&poisto_pvm_lte={now}", **kela_headers)
        self.assertEqual(resp.status_code, 200)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_filters_wrong_values(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        now = datetime.datetime.now().astimezone()
        earlier = now - datetime.timedelta(hours=2)
        now = now.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        earlier = earlier.strftime("%Y-%m-%dT%H:%M:%S%z").replace("+", "%2B")
        resp = client.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={now}&poisto_pvm_lte={earlier}", **kela_headers)
        self.assertEqual(resp.status_code, 400)
        assert_validation_error(
            resp, "poisto_pvm_lte", "GE022", "Greater than date filter value needs to be before less than date filter."
        )

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_deleted_varhaiskasvatussuhde(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma=1, tunniste="kela_testing_jm03")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        existing_korjaustiedot_poistetut_count = resp_content["count"]

        resp_vakasuhde_delete = client_tester2.delete(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/")
        assert_status_code(resp_vakasuhde_delete, 204)

        deleted_vakasuhde = Varhaiskasvatussuhde.history.filter(id=vakasuhde.id, history_type="-").order_by("history_id").last()
        deleted_vakasuhde_history_date = deleted_vakasuhde.history_date.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        expected_result = {
            "vakasuhde_id": vakasuhde.id,
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "120699-985W",
            "tietue": "K",
            "vakasuhde_alkamis_pvm": "0001-01-01",
            "vakasuhde_paattymis_pvm": "0001-01-01",
            "vakasuhde_alkuperainen_alkamis_pvm": "2021-01-05",
            "vakasuhde_alkuperainen_paattymis_pvm": "2022-01-03",
            "vakasuhde_muutos_pvm": deleted_vakasuhde_history_date,
        }
        self.assertEqual(resp_content["count"], existing_korjaustiedot_poistetut_count + 1)
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(expected_result, resp_content["results"])

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_deleted_varhaiskasvatuspaatos(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos4")
        vakasuhteet = Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos_id=vakapaatos.id)

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        existing_korjaustiedot_poistetut_count = resp_content["count"]

        second_vakasuhde_id = -1
        for index, vakasuhde in enumerate(vakasuhteet):
            if index == 1:
                second_vakasuhde_id = vakasuhde.id
            resp_vakasuhde_delete = client_tester2.delete(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/")
            assert_status_code(resp_vakasuhde_delete, 204)

        deleted_vakasuhde = (
            Varhaiskasvatussuhde.history.filter(id=second_vakasuhde_id, history_type="-").order_by("history_id").last()
        )
        deleted_vakasuhde_history_date = deleted_vakasuhde.history_date.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        resp_vakapaatos_delete = client_tester2.delete(f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/")
        assert_status_code(resp_vakapaatos_delete, 204)

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        expected_result = {
            "vakasuhde_id": second_vakasuhde_id,
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "120699-985W",
            "tietue": "K",
            "vakasuhde_alkamis_pvm": "0001-01-01",
            "vakasuhde_paattymis_pvm": "0001-01-01",
            "vakasuhde_alkuperainen_alkamis_pvm": "2021-01-05",
            "vakasuhde_alkuperainen_paattymis_pvm": "2022-01-03",
            "vakasuhde_muutos_pvm": deleted_vakasuhde_history_date,
        }
        self.assertEqual(resp_content["count"], existing_korjaustiedot_poistetut_count + len(vakasuhteet))
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(expected_result, resp_content["results"])

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_deleted_lapsi(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos4")
        vakasuhteet = Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos_id=vakapaatos.id)
        lapsi = Lapsi.objects.get(id=vakapaatos.lapsi_id)

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        existing_korjaustiedot_poistetut_count = resp_content["count"]

        second_vakasuhde_id = -1
        for index, vakasuhde in enumerate(vakasuhteet):
            if index == 1:
                second_vakasuhde_id = vakasuhde.id
            resp_vakasuhde_delete = client_tester2.delete(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde.id}/")
            assert_status_code(resp_vakasuhde_delete, 204)

        deleted_vakasuhde = (
            Varhaiskasvatussuhde.history.filter(id=second_vakasuhde_id, history_type="-").order_by("history_id").last()
        )
        deleted_vakasuhde_history_date = deleted_vakasuhde.history_date.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        resp_vakapaatos_delete = client_tester2.delete(f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/")
        assert_status_code(resp_vakapaatos_delete, 204)

        resp_lapsi_delete = client_tester2.delete(f"/api/v1/lapset/{lapsi.id}/")
        assert_status_code(resp_lapsi_delete, 204)

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        expected_result = {
            "vakasuhde_id": second_vakasuhde_id,
            "kotikunta_koodi": "091",
            "tallentajakunta_koodi": "091",
            "henkilotunnus": "120699-985W",
            "tietue": "K",
            "vakasuhde_alkamis_pvm": "0001-01-01",
            "vakasuhde_paattymis_pvm": "0001-01-01",
            "vakasuhde_alkuperainen_alkamis_pvm": "2021-01-05",
            "vakasuhde_alkuperainen_paattymis_pvm": "2022-01-03",
            "vakasuhde_muutos_pvm": deleted_vakasuhde_history_date,
        }
        self.assertEqual(resp_content["count"], existing_korjaustiedot_poistetut_count + len(vakasuhteet))
        assert_expected_result_in_list_of_dicts_with_slight_time_difference_allowed(expected_result, resp_content["results"])

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_instant_delete(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 11
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        vakapaatos = Varhaiskasvatuspaatos.objects.get(lahdejarjestelma=1, tunniste="testing-varhaiskasvatuspaatos4")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_poistetut = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_poistetut_content = json.loads(resp_kela_api_poistetut.content)
        existing_poistetut_count = resp_poistetut_content["count"]

        vakasuhde = {
            "varhaiskasvatuspaatos": f"/api/v1/varhaiskasvatuspaatokset/{vakapaatos.id}/",
            "toimipaikka": "/api/v1/toimipaikat/5/",
            "alkamis_pvm": "2021-02-01",
            "paattymis_pvm": "2022-03-02",
            "lahdejarjestelma": "1",
        }

        resp_vakasuhde_create = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", vakasuhde)
        assert_status_code(resp_vakasuhde_create, 201)
        create_id = json.loads(resp_vakasuhde_create.content)["id"]

        resp_vakasuhde_delete = client_tester2.delete(f"/api/v1/varhaiskasvatussuhteet/{create_id}/")
        assert_status_code(resp_vakasuhde_delete, 204)

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_poistetut_count)

    def test_reporting_api_kela_etuusmaksatus_korjaustiedot_poistetut_non_applicable_data(self):
        client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 11
        client_tester5 = SetUpTestClient("tester5").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 2
        client_tester_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        public_vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma="1", tunniste="kela_testing_public_tilapainen")
        private_vakasuhde = Varhaiskasvatussuhde.objects.get(lahdejarjestelma="1", tunniste="kela_testing_private")

        datetime_gte = _get_iso_datetime_now()

        resp_kela_api_poistetut = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_poistetut_content = json.loads(resp_kela_api_poistetut.content)
        existing_poistetut_count = resp_poistetut_content["count"]

        resp_vakasuhde_update = client_tester2.delete(f"/api/v1/varhaiskasvatussuhteet/{public_vakasuhde.id}/")
        assert_status_code(resp_vakasuhde_update, 204)

        resp_vakasuhde_update = client_tester5.delete(f"/api/v1/varhaiskasvatussuhteet/{private_vakasuhde.id}/")
        assert_status_code(resp_vakasuhde_update, 204)

        resp_kela_api = client_tester_kela.get(
            f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers
        )
        resp_content = json.loads(resp_kela_api.content)
        self.assertEqual(resp_content["count"], existing_poistetut_count)

    def test_reporting_api_kela_etuusmaksatus_aloittaneet_maaraaikaiset_poistetut_duplicates(self):
        def _delete_vakasuhde_objects():
            for vakasuhde_id in vakasuhde_id_list:
                assert_status_code(
                    client_tester2.delete(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde_id}/"), status.HTTP_204_NO_CONTENT
                )
            vakasuhde_id_list.clear()

        client_kela = SetUpTestClient("kela_luovutuspalvelu").client()
        client_tester2 = SetUpTestClient("tester2").client()

        # Edit existing varhaiskasvatussuhde of Lapsi so we can add 3 more
        assert_status_code(
            client_tester2.patch(
                "/api/v1/varhaiskasvatussuhteet/1:testing-varhaiskasvatussuhde4/", {"paattymis_pvm": "2019-01-01"}
            ),
            status.HTTP_200_OK,
        )

        vakasuhde_aloittanut = {
            "varhaiskasvatuspaatos_tunniste": "testing-varhaiskasvatuspaatos4",
            "toimipaikka_oid": "1.2.246.562.10.9395737548817",
            "alkamis_pvm": "2022-05-01",
            "lahdejarjestelma": "1",
        }
        vakasuhde_maaraaikainen = {
            "varhaiskasvatuspaatos_tunniste": "testing-varhaiskasvatuspaatos4",
            "toimipaikka_oid": "1.2.246.562.10.9395737548817",
            "alkamis_pvm": "2022-05-01",
            "paattymis_pvm": "2022-12-31",
            "lahdejarjestelma": "1",
        }

        vakasuhde_id_list = []

        for url, suhde_obj in (("aloittaneet", vakasuhde_aloittanut), ("maaraaikaiset", vakasuhde_maaraaikainen)):
            # Start from zero
            _delete_vakasuhde_objects()

            resp = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", suhde_obj)
            assert_status_code(resp, status.HTTP_201_CREATED)
            vakasuhde_id_list.append(json.loads(resp.content)["id"])

            datetime_gte = _get_iso_datetime_now()

            # Delete Varhaiskasvatussuhde and create a different one
            _delete_vakasuhde_objects()
            suhde_obj["alkamis_pvm"] = "2022-05-02"
            resp = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", suhde_obj)
            assert_status_code(resp, status.HTTP_201_CREATED)
            vakasuhde_id_list.append(json.loads(resp.content)["id"])

            # Real change (1 deleted, 1 different added)
            resp = client_kela.get(f"{kela_base_url}{url}/?luonti_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            result_list = json.loads(resp.content)["results"]
            self.assertEqual(len(result_list), 1)
            self.assertEqual(result_list[0]["vakasuhde_alkamis_pvm"], suhde_obj["alkamis_pvm"])

            resp = client_kela.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            result_list = json.loads(resp.content)["results"]
            self.assertEqual(len(result_list), 1)
            self.assertEqual(result_list[0]["vakasuhde_alkuperainen_alkamis_pvm"], "2022-05-01")

            # Edit varhaiskasvatussuhde to be identical
            assert_status_code(
                client_tester2.patch(f"/api/v1/varhaiskasvatussuhteet/{vakasuhde_id_list[-1]}/", {"alkamis_pvm": "2022-05-01"}),
                status.HTTP_200_OK,
            )

            # No change (1 deleted, 1 added)
            resp = client_kela.get(f"{kela_base_url}{url}/?luonti_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            self.assertEqual(len(json.loads(resp.content)["results"]), 0)

            resp = client_kela.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            self.assertEqual(len(json.loads(resp.content)["results"]), 0)

            _delete_vakasuhde_objects()
            suhde_obj["alkamis_pvm"] = "2022-05-01"

            # Delete 1, add 3 -> 2 added, 0 deleted
            resp = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", suhde_obj)
            assert_status_code(resp, status.HTTP_201_CREATED)
            vakasuhde_id_list.append(json.loads(resp.content)["id"])

            datetime_gte = _get_iso_datetime_now()

            _delete_vakasuhde_objects()

            for i in range(3):
                resp = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", suhde_obj)
                assert_status_code(resp, status.HTTP_201_CREATED)
                vakasuhde_id_list.append(json.loads(resp.content)["id"])

            # Real change (1 deleted, 3 added)
            resp = client_kela.get(f"{kela_base_url}{url}/?luonti_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            results_json = json.loads(resp.content)["results"]
            self.assertEqual(len(results_json), 0)
            for result in results_json:
                self.assertEqual(result["vakasuhde_alkamis_pvm"], suhde_obj["alkamis_pvm"])

            resp = client_kela.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            self.assertEqual(len(json.loads(resp.content)["results"]), 0)

            _delete_vakasuhde_objects()

            # Delete 3, add 1 -> 0 added, 2 deleted
            for i in range(3):
                resp = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", suhde_obj)
                assert_status_code(resp, status.HTTP_201_CREATED)
                vakasuhde_id_list.append(json.loads(resp.content)["id"])

            datetime_gte = _get_iso_datetime_now()

            _delete_vakasuhde_objects()

            resp = client_tester2.post("/api/v1/varhaiskasvatussuhteet/", suhde_obj)
            assert_status_code(resp, status.HTTP_201_CREATED)
            vakasuhde_id_list.append(json.loads(resp.content)["id"])

            # Real change (3 deleted, 1 added)
            resp = client_kela.get(f"{kela_base_url}{url}/?luonti_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            self.assertEqual(len(json.loads(resp.content)["results"]), 0)

            resp = client_kela.get(f"{kela_base_url}korjaustiedotpoistetut/?poisto_pvm_gte={datetime_gte}", **kela_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            results_json = json.loads(resp.content)["results"]
            self.assertEqual(len(results_json), 0)
            for result in results_json:
                self.assertEqual(result["vakasuhde_alkuperainen_alkamis_pvm"], suhde_obj["alkamis_pvm"])

    def test_api_error_report_lapset(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        client = SetUpTestClient("tester10").client()
        resp_empty = client.get(f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/")
        assert_status_code(resp_empty, status.HTTP_200_OK)
        self.assertEqual(json.loads(resp_empty.content)["count"], 0)

    def test_api_error_report_lapset_no_permissions(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        url = f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/"

        # No permissions to Organisaatio
        client_no_permissions_1 = SetUpTestClient("tester10").client()
        resp_no_permissions_1 = client_no_permissions_1.get(url)
        assert_status_code(resp_no_permissions_1, status.HTTP_404_NOT_FOUND)

        # No permissions to correct groups
        client_no_permissions_2 = SetUpTestClient("vakatietojen_toimipaikka_tallentaja").client()
        resp_no_permissions_2 = client_no_permissions_2.get(url)
        assert_status_code(resp_no_permissions_2, status.HTTP_404_NOT_FOUND)

        # No view_lapsi permission
        client_no_permissions_2 = SetUpTestClient("henkilosto_tallentaja_93957375488").client()
        resp_no_permissions_2 = client_no_permissions_2.get(url)
        assert_status_code(resp_no_permissions_2, status.HTTP_404_NOT_FOUND)

    def test_api_error_report_lapset_huoltajatiedot_kunnallinen(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        lapsi = Lapsi.objects.get(vakatoimija=vakajarjestaja, henkilo__henkilo_oid="1.2.246.562.24.6779627637492")

        # Make Lapsi over 8 years old
        Henkilo.objects.filter(lapsi=lapsi).update(syntyma_pvm=datetime.date(year=2000, month=1, day=1))

        # Remove paattymis_pvm from Maksutieto
        Maksutieto.objects.filter(huoltajuussuhteet__lapsi=lapsi).update(paattymis_pvm=None)

        # Set paattymis_pvm for Varhaiskasvatuspaatos
        yesterday = datetime.date.today() - datetime.timedelta(days=1)
        Varhaiskasvatuspaatos.objects.filter(lapsi=lapsi).update(paattymis_pvm=yesterday)

        # Set paattymis_pvm for Varhaiskasvatussuhde so that error is not raised
        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).update(paattymis_pvm=yesterday)

        client = SetUpTestClient("tester10").client()
        resp = client.get(f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/")
        self._verify_error_report_result(resp, ["MA015", "MA016"])

        # Set Maksutieto alkamis_pvm to tomorrow, MA015 should not be raised
        tomorrow = datetime.date.today() + datetime.timedelta(days=1)
        Maksutieto.objects.filter(huoltajuussuhteet__lapsi=lapsi).update(alkamis_pvm=tomorrow)
        resp = client.get(f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/")
        self._verify_error_report_result(resp, ["MA016"])

        # Make Lapsi under 8 years old, MA016 should not be raised
        six_years_ago = datetime.date.today().year - 6
        Henkilo.objects.filter(lapsi=lapsi).update(syntyma_pvm=datetime.date(year=six_years_ago, month=1, day=1))
        # Set Maksutieto asiakasmaksu > MAXIMUM_ASIAKASMAKSU
        Maksutieto.objects.filter(huoltajuussuhteet__lapsi=lapsi).update(asiakasmaksu=MAXIMUM_ASIAKASMAKSU + 1)
        resp = client.get(f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/")
        self._verify_error_report_result(resp, ["MA020"])

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2022-02-01")
    def test_api_error_report_lapset_huoltajatiedot_yksityinen(self):
        organisaatio_yksityinen = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        organisaatio_kunnallinen = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.34683023489")
        lapsi_yksityinen = Lapsi.objects.get(tunniste="testing-lapsi1")
        lapsi_kunnallinen = Lapsi.objects.get(tunniste="testing-lapsi3")
        lapsi_paos = Lapsi.objects.get(tunniste="testing-lapsi4")
        lapsi_paos_palveluseteli = Lapsi.objects.get(tunniste="testing-lapsi8")

        # Fix existing errors
        (
            Henkilo.objects.filter(lapsi__in=(lapsi_paos, lapsi_yksityinen, lapsi_kunnallinen)).update(
                syntyma_pvm=datetime.date(year=2017, month=1, day=1)
            )
        )

        paos_maksutieto = {
            "lapsi_tunniste": "testing-lapsi4",
            "lahdejarjestelma": "1",
            "huoltajat": [{"henkilotunnus": "110548-316P", "etunimet": "Huoltaja", "sukunimi": "Vanhanen"}],
            "maksun_peruste_koodi": "mp02",
            "palveluseteli_arvo": 500,
            "asiakasmaksu": 0,
            "perheen_koko": 3,
            "alkamis_pvm": "2019-09-01",
        }

        client = SetUpTestClient("tester2").client()
        assert_status_code(
            client.post("/api/v1/maksutiedot/", json.dumps(paos_maksutieto), content_type="application/json"),
            status.HTTP_201_CREATED,
        )

        # Set Maksutieto asiakasmaksu > MAXIMUM_ASIAKASMAKSU
        Maksutieto.objects.filter(
            huoltajuussuhteet__lapsi__in=(
                lapsi_yksityinen,
                lapsi_paos,
            )
        ).update(asiakasmaksu=MAXIMUM_ASIAKASMAKSU + 1)

        # Two errors for kunnallinen (Maksutieto of lapsi_paos & lapsi_paos_palveluseteli)
        resp = client.get(f"/api/v1/vakajarjestajat/{organisaatio_kunnallinen.id}/error-report-lapset/")
        self._verify_error_report_result(resp, [["MA020"], ["MA021"]])

        # Only one error for yksityinen (no errors for lapsi_paos)
        client = SetUpTestClient("tester7").client()
        resp = client.get(f"/api/v1/vakajarjestajat/{organisaatio_yksityinen.id}/error-report-lapset/")
        self._verify_error_report_result(resp, [])

        # Set palvelseteli_arvo to something else than 0
        Maksutieto.objects.filter(huoltajuussuhteet__lapsi=lapsi_paos_palveluseteli).update(palveluseteli_arvo=10)

        # Palveluseteli error disappears
        client = SetUpTestClient("tester2").client()
        resp = client.get(f"/api/v1/vakajarjestajat/{organisaatio_kunnallinen.id}/error-report-lapset/")
        self._verify_error_report_result(resp, ["MA020"])

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2021-01-01")
    def test_api_error_report_lapset_vakatiedot(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        lapsi = Lapsi.objects.get(vakatoimija=vakajarjestaja, henkilo__henkilo_oid="1.2.246.562.24.8925547856499")

        # Make Henkilo over 8 years old and not yksiloity
        Henkilo.objects.filter(lapsi=lapsi).update(syntyma_pvm=datetime.date(year=2000, month=1, day=1), vtj_yksiloity=False)

        # Make Varhaiskasvatussuhde start before Varhaiskasvatuspaatos
        # and remove paattymis_pvm from Varhaiskasvatuspaatos and Varhaiskasvatussuhde
        today = datetime.date(year=2021, month=1, day=1)
        yesterday = today - datetime.timedelta(days=1)
        Varhaiskasvatuspaatos.objects.filter(lapsi=lapsi).update(alkamis_pvm=today, paattymis_pvm=None)
        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).update(alkamis_pvm=yesterday, paattymis_pvm=None)

        # Set paattymis_pvm for Maksutieto so that error is not raised
        Maksutieto.objects.filter(huoltajuussuhteet__lapsi=lapsi).update(paattymis_pvm=yesterday)

        url = f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/"
        client = SetUpTestClient("tester10").client()

        resp = client.get(url)
        self._verify_error_report_result(resp, ["VP013", "VP002", "HE017"])

        # Make Henkilo under 8 years old and yksiloity so that errors are not raised
        Henkilo.objects.filter(lapsi=lapsi).update(syntyma_pvm=datetime.date(year=2017, month=1, day=1), vtj_yksiloity=True)
        # Set alkamis_pvm for Varhaiskasvatussuhde so that error is not raised
        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).update(alkamis_pvm=today)

        # Henkilo is missing henkilotunnus
        Henkilo.objects.filter(lapsi=lapsi).update(henkilotunnus="")

        resp = client.get(url)
        self._verify_error_report_result(resp, ["HE018"])

        # Set henkilotunnus for henkilo so that error is not raised
        Henkilo.objects.filter(lapsi=lapsi).update(henkilotunnus="henkilotunnus")

        # Set paattymis_pvm for Varhaiskasvatuspaatos
        Varhaiskasvatuspaatos.objects.filter(lapsi=lapsi).update(paattymis_pvm=today)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VS012"])

        # Set paattymis_pvm for Varhaiskasvatussuhde to be after Varhaiskasvatuspaatos
        tomorrow = today + datetime.timedelta(days=1)
        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).update(paattymis_pvm=tomorrow)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VP003"])

        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).update(paattymis_pvm=today)

        # Set paattymis_pvm for Varhaiskasvatussuhde related Toimipaikka
        Toimipaikka.objects.filter(organisaatio_oid="1.2.246.562.10.2565458382544").update(paattymis_pvm=yesterday)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VS015"])
        Varhaiskasvatuspaatos.objects.filter(lapsi=lapsi).update(paattymis_pvm=None)
        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).update(paattymis_pvm=None)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VS015"])

        # Remove Varhaiskasvatussuhde
        Varhaiskasvatussuhde.objects.filter(varhaiskasvatuspaatos__lapsi=lapsi).delete()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VS014"])

        # Remove Varhaiskasvatuspaatos
        Varhaiskasvatuspaatos.objects.filter(lapsi=lapsi).delete()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VP012"])

    def test_api_error_report_lapset_huoltajatiedot_vakatiedot(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        lapsi = Lapsi.objects.get(vakatoimija=vakajarjestaja, henkilo__henkilo_oid="1.2.246.562.24.6779627637492")

        # Make Lapsi over 8 years old
        Henkilo.objects.filter(lapsi=lapsi).update(syntyma_pvm=datetime.date(year=2000, month=1, day=1))

        # Remove paattymis_pvm from Maksutieto
        Maksutieto.objects.filter(huoltajuussuhteet__lapsi=lapsi).update(paattymis_pvm=None)

        # Remove paattymis_pvm from Varhaiskasvatuspaatos
        Varhaiskasvatuspaatos.objects.filter(lapsi=lapsi).update(paattymis_pvm=None)

        client = SetUpTestClient("tester10").client()
        resp = client.get(f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-lapset/")
        self._verify_error_report_result(resp, ["MA016", "VP013"])

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2022-01-01")
    def test_api_error_report_tyontekijat(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        tyontekija = Tyontekija.objects.get(vakajarjestaja=vakajarjestaja, henkilo__henkilo_oid="1.2.246.562.24.2431884920041")

        client = SetUpTestClient("henkilosto_tallentaja_93957375488").client()
        url = f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-tyontekijat/"

        # Make Henkilo not yksiloity
        Henkilo.objects.filter(tyontekijat=tyontekija).update(vtj_yksiloity=False)

        # Make Tyoskentelypaikka start before Palvelussuhde
        # and remove paattymis_pvm from Palvelussuhde and Tyoskentelypaikka
        today = datetime.date(year=2022, month=1, day=1)
        yesterday = today - datetime.timedelta(days=1)
        Palvelussuhde.objects.filter(tyontekija=tyontekija).update(alkamis_pvm=today, paattymis_pvm=None)
        Tyoskentelypaikka.objects.filter(palvelussuhde__tyontekija=tyontekija).update(alkamis_pvm=yesterday, paattymis_pvm=None)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TA008", "HE017"])

        # Make Henkilo yksiloity so that error is not raised
        Henkilo.objects.filter(tyontekijat=tyontekija).update(vtj_yksiloity=True)
        # Set alkamis_pvm for Tyoskentelypaikka so that error is not raised
        Tyoskentelypaikka.objects.filter(palvelussuhde__tyontekija=tyontekija).update(alkamis_pvm=today)

        # Henkilo is missing henkilotunnus
        Henkilo.objects.filter(tyontekijat=tyontekija).update(henkilotunnus="")

        resp = client.get(url)
        self._verify_error_report_result(resp, ["HE018"])

        # Set henkilotunnus for Henkilo so that error is not raised
        Henkilo.objects.filter(tyontekijat=tyontekija).update(henkilotunnus="henkilotunnus")

        # Set paattymis_pvm for Palvelussuhde
        Palvelussuhde.objects.filter(tyontekija=tyontekija).update(paattymis_pvm=today)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TA013"])

        # Set paattymis_pvm for Tyoskentelypaikka to be after Palvelussuhde
        tomorrow = today + datetime.timedelta(days=1)
        Tyoskentelypaikka.objects.filter(palvelussuhde__tyontekija=tyontekija).update(paattymis_pvm=tomorrow)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TA006"])

        Tyoskentelypaikka.objects.filter(palvelussuhde__tyontekija=tyontekija).update(paattymis_pvm=today)

        # Set paattymis_pvm for Tyoskentelypaikka related Toimipaikka
        Toimipaikka.objects.filter(tyoskentelypaikat__palvelussuhde__tyontekija=tyontekija).update(paattymis_pvm=yesterday)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TA016"])
        Tyoskentelypaikka.objects.filter(palvelussuhde__tyontekija=tyontekija).update(paattymis_pvm=None)
        Palvelussuhde.objects.filter(tyontekija=tyontekija).update(paattymis_pvm=None)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TA016"])

        # Remove paattymis_pvm from Toimipaikka so that error is not raised
        Toimipaikka.objects.filter(tyoskentelypaikat__palvelussuhde__tyontekija=tyontekija).update(paattymis_pvm=None)

        # Create situations where active Palvelussuhde does not have active Tyoskentelypaikka or PidempiPoissaolo
        palvelussuhde_tunniste = "testing-palvelussuhde5"
        tyoskentelypaikka_1_tunniste = "testing-tyoskentelypaikka5-1"
        tyoskentelypaikka_2_tunniste = "testing-tyoskentelypaikka5-2"
        pidempi_poissaolo_tunniste = "pidempi_poissaolo500"
        Tyoskentelypaikka.objects.filter(tunniste=tyoskentelypaikka_1_tunniste).update(paattymis_pvm=yesterday)
        resp = client.get(url)
        self._verify_error_report_result(resp, [])
        Tyoskentelypaikka.objects.filter(tunniste=tyoskentelypaikka_2_tunniste).update(paattymis_pvm=yesterday)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["PS009"])
        pidempi_poissaolo = {
            "lahdejarjestelma": "1",
            "palvelussuhde_tunniste": palvelussuhde_tunniste,
            "alkamis_pvm": "2022-01-01",
            "paattymis_pvm": "2023-01-01",
            "tunniste": pidempi_poissaolo_tunniste,
        }
        assert_status_code(client.post("/api/henkilosto/v1/pidemmatpoissaolot/", pidempi_poissaolo), status.HTTP_201_CREATED)
        resp = client.get(url)
        self._verify_error_report_result(resp, [])
        PidempiPoissaolo.objects.filter(tunniste=pidempi_poissaolo_tunniste).update(alkamis_pvm="2022-06-01")
        resp = client.get(url)
        self._verify_error_report_result(resp, ["PS009"])

        # Remove Tyoskentelypaikka
        Tyoskentelypaikka.objects.filter(palvelussuhde__tyontekija=tyontekija).delete()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TA014"])

        # Remove Palvelussuhde (PidempiPoissaolo must be removed as well)
        PidempiPoissaolo.objects.filter(palvelussuhde__tyontekija=tyontekija).delete()
        Palvelussuhde.objects.filter(tyontekija=tyontekija).delete()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["PS008"])

        # Remove Tutkinto
        Tutkinto.objects.filter(vakajarjestaja=vakajarjestaja, henkilo=tyontekija.henkilo).delete()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TU004"])

    def test_api_error_report_tyontekijat_no_permissions(self):
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.34683023489")
        url = f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-tyontekijat/"

        # No view_tyontekija permissions
        client_no_permissions_1 = SetUpTestClient("tester2").client()
        resp_no_permissions_1 = client_no_permissions_1.get(url)
        assert_status_code(resp_no_permissions_1, status.HTTP_404_NOT_FOUND)

        # No permissions to correct groups
        client_no_permissions_2 = SetUpTestClient("tyontekija_toimipaikka_tallentaja_9395737548815").client()
        resp_no_permissions_2 = client_no_permissions_2.get(url)
        assert_status_code(resp_no_permissions_2, status.HTTP_404_NOT_FOUND)

        # No permissions to correct Organisaatio
        client_no_permissions_3 = SetUpTestClient("henkilosto_tallentaja_93957375488").client()
        resp_no_permissions_3 = client_no_permissions_3.get(url)
        assert_status_code(resp_no_permissions_3, status.HTTP_404_NOT_FOUND)

    def test_api_error_report_filter(self):
        vakajarjestaja_1 = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.34683023489")
        vakajarjestaja_2 = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        Varhaiskasvatussuhde.objects.filter(tunniste="testing-varhaiskasvatussuhde3").update(alkamis_pvm="2017-01-01")

        lapsi_url = f"/api/v1/vakajarjestajat/{vakajarjestaja_1.id}/error-report-lapset/"
        lapsi_client = SetUpTestClient("tester2").client()

        resp = lapsi_client.get(lapsi_url)
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("VP002", resp_string)
        self.assertIn("VP013", resp_string)
        self.assertIn("1.2.246.562.24.6815981182311", resp_string)
        self.assertIn("1.2.246.562.24.49084901392", resp_string)

        resp = lapsi_client.get(f"{lapsi_url}?error=VP002")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("VP013", resp_string)
        self.assertIn("VP002", resp_string)

        # Test filter multiple error codes
        resp = lapsi_client.get(f"{lapsi_url}?error=VP013,VP002")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("VP002", resp_string)
        self.assertIn("VP013", resp_string)

        resp = lapsi_client.get(f"{lapsi_url}?error=noerrorlikethis")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(0, len(json.loads(resp.content)["results"]))

        resp = lapsi_client.get(f"{lapsi_url}?search=1.2.246.562.24.49084901392")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("1.2.246.562.24.6815981182311", resp_string)
        self.assertIn("1.2.246.562.24.49084901392", resp_string)

        # Test exclude error codes
        resp = lapsi_client.get(f"{lapsi_url}?error=VP013&exclude_errors=true")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("VP002", resp_string)
        self.assertNotIn("VP013", resp_string)

        # Test exclude multiple error codes
        resp = lapsi_client.get(f"{lapsi_url}?error=VP013,VP002&exclude_errors=true")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("VP002", resp_string)
        self.assertNotIn("VP013", resp_string)

        # Test filter with rows_filter
        lapsi = Lapsi.objects.get(tunniste="testing-lapsi8")
        resp = lapsi_client.get(f"{lapsi_url}?rows_filter={lapsi.id}")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("MA021", resp_string)

        toimipaikka_client = SetUpTestClient("pkvakajarjestaja2").client()
        toimipaikka_url = f"/api/v1/vakajarjestajat/{vakajarjestaja_2.id}/error-report-toimipaikat/"
        resp = toimipaikka_client.get(toimipaikka_url)
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("TP023", resp_string)
        self.assertIn("TO005", resp_string)
        self.assertIn("KP005", resp_string)
        self.assertIn("Espoo yksityinen", resp_string)
        self.assertIn("Espoo_3", resp_string)

        resp = toimipaikka_client.get(f"{toimipaikka_url}?error=TP023&search=Espoo_3")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("TO005", resp_string)
        self.assertNotIn("KP005", resp_string)
        self.assertNotIn("Espoo yksityinen", resp_string)
        self.assertIn("TP023", resp_string)
        self.assertIn("Espoo_3", resp_string)

        # Test filter multiple error codes
        resp = toimipaikka_client.get(f"{toimipaikka_url}?error=TP023,KP005")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("TP023", resp_string)
        self.assertIn("KP005", resp_string)
        self.assertNotIn("TO005", resp_string)

        resp = toimipaikka_client.get(f"{toimipaikka_url}?error=noerrorlikethis")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(0, len(json.loads(resp.content)["results"]))

        # Test exclude error codes
        resp = toimipaikka_client.get(f"{toimipaikka_url}?error=TP023&exclude_errors=true")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("TP023", resp_string)
        self.assertIn("TO005", resp_string)
        self.assertIn("KP005", resp_string)

        # Test exclude multiple error codes
        resp = toimipaikka_client.get(f"{toimipaikka_url}?error=TP023,KP005&exclude_errors=true")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("TP023", resp_string)
        self.assertIn("TO005", resp_string)
        self.assertNotIn("KP005", resp_string)

        # Test filter with rows_filter
        toimipaikka = Toimipaikka.objects.get(organisaatio_oid="1.2.246.562.10.2935996863483")
        toimipaikka2 = Toimipaikka.objects.get(organisaatio_oid="1.2.246.562.10.9395737548817")
        resp = toimipaikka_client.get(f"{toimipaikka_url}?rows_filter={toimipaikka.id},{toimipaikka2.id}")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("TO005", resp_string)
        self.assertNotIn("TP023", resp_string)

        tyontekija_client = SetUpTestClient("tyontekija_tallentaja").client()
        tyontekija_url = f"/api/v1/vakajarjestajat/{vakajarjestaja_1.id}/error-report-tyontekijat/"
        resp = tyontekija_client.get(tyontekija_url)
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("TA014", resp_string)
        self.assertIn("PS008", resp_string)
        self.assertIn("Calervo", resp_string)
        self.assertIn("Bella", resp_string)

        resp = tyontekija_client.get(f"{tyontekija_url}?error=TA014")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("TA014", resp_string)
        self.assertNotIn("PS008", resp_string)

        # Test filter multiple error codes
        resp = tyontekija_client.get(f"{tyontekija_url}?error=PS008,PS009")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("PS008", resp_string)
        self.assertIn("PS009", resp_string)
        self.assertNotIn("TA014", resp_string)

        resp = tyontekija_client.get(f"{tyontekija_url}?error=noerrorlikethis")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(0, len(json.loads(resp.content)["results"]))

        resp = tyontekija_client.get(f"{tyontekija_url}?search=BeL")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("Calervo", resp_string)
        self.assertIn("Bella", resp_string)

        # Test exclude error codes
        resp = tyontekija_client.get(f"{tyontekija_url}?error=PS008&exclude_errors=true")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("PS008", resp_string)
        self.assertIn("PS009", resp_string)
        self.assertIn("TA014", resp_string)

        # Test exclude multiple error codes
        resp = tyontekija_client.get(f"{tyontekija_url}?error=PS008,PS009&exclude_errors=true")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("PS008", resp_string)
        self.assertNotIn("PS009", resp_string)
        self.assertIn("TA014", resp_string)

        # Test filter lowercase error codes
        resp = tyontekija_client.get(f"{tyontekija_url}?error=PS008,ps009")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("PS008", resp_string)
        self.assertIn("PS009", resp_string)
        self.assertNotIn("TA014", resp_string)

        # Test filter lowercase partially complete error codes
        resp = tyontekija_client.get(f"{tyontekija_url}?error=ps")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertIn("PS008", resp_string)
        self.assertIn("PS009", resp_string)
        self.assertNotIn("TA014", resp_string)

        # Test filter with rows_filter
        tyontekija = Tyontekija.objects.get(henkilo__henkilo_oid="1.2.246.562.24.2431884920043")
        resp = tyontekija_client.get(f"{tyontekija_url}?rows_filter={tyontekija.id}")
        assert_status_code(resp, status.HTTP_200_OK)
        resp_string = resp.content.decode("utf8")
        self.assertNotIn("PS008", resp_string)

    def test_api_error_report_toimipaikat_no_errors(self):
        client = SetUpTestClient("tester10").client()
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        resp_no_errors = client.get(f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-toimipaikat/")
        assert_status_code(resp_no_errors, status.HTTP_200_OK)
        self.assertEqual(json.loads(resp_no_errors.content)["count"], 0)

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2022-01-01")
    def test_api_error_report_toimipaikat(self):
        today = datetime.date(year=2022, month=1, day=1)
        yesterday = today - datetime.timedelta(days=1)
        tomorrow = today + datetime.timedelta(days=1)
        client = SetUpTestClient("tester10").client()
        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        toimipaikka = Toimipaikka.objects.get(organisaatio_oid="1.2.246.562.10.2565458382544")
        url = f"/api/v1/vakajarjestajat/{vakajarjestaja.id}/error-report-toimipaikat/"

        # Create situations where toimipaikka has passive kasvatusopillinen_jarjestelma_koodi
        toimipaikka.kasvatusopillinen_jarjestelma_koodi = "kj99"
        toimipaikka.save()
        kj99_code = Z2_Code.objects.get(
            koodisto__name=Koodistot.kasvatusopillinen_jarjestelma_koodit.value, code_value__iexact="kj99"
        )
        # Is passive today but Toimipaikka is still active
        kj99_code.paattymis_pvm = yesterday
        kj99_code.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TP027"])
        # Ends before Toimipaikka starts
        kj99_code.paattymis_pvm = "2018-04-30"
        kj99_code.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TP027"])
        # Ends before Toimipaikka ends
        kj99_code.paattymis_pvm = "2020-04-30"
        kj99_code.save()
        toimipaikka.paattymis_pvm = "2030-01-01"
        toimipaikka.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TP027"])

        # Reset paattymis_pvm and kasvatusopillinen_jarjestelma_koodi so that errors are not raised
        toimipaikka.paattymis_pvm = None
        toimipaikka.kasvatusopillinen_jarjestelma_koodi = "kj03"
        toimipaikka.save()

        # Set toiminnallinenpainotus_kytkin and kielipainotus_kytkin True when Toimipaikka does not have
        # painotus objects
        toimipaikka.toiminnallinenpainotus_kytkin = True
        toimipaikka.kielipainotus_kytkin = True
        toimipaikka.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TO005", "KP005"])

        # Set toiminnallinenpainotus_kytkin and kielipainotus_kytkin False when Toimipaikka has painotus objects
        ToiminnallinenPainotus.objects.create(toimipaikka=toimipaikka, toimintapainotus_koodi="TP01", alkamis_pvm=today)
        KieliPainotus.objects.create(toimipaikka=toimipaikka, kielipainotus_koodi="FI", alkamis_pvm=today)
        toimipaikka.toiminnallinenpainotus_kytkin = False
        toimipaikka.kielipainotus_kytkin = False
        toimipaikka.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TO004", "KP004", "KP006"])

        toimipaikka.toiminnallinenpainotus_kytkin = True
        toimipaikka.kielipainotus_kytkin = True

        # Add kielipainotustyyppi_koodi to KieliPainotus to make KP006 error disappear
        KieliPainotus.objects.filter(toimipaikka=toimipaikka).update(kielipainotustyyppi_koodi="KI01")

        # Set paattymis_pvm for Toimipaikka while painotus, vakasuhde, and tyoskentelypaikka objects do not have it
        ToiminnallinenPainotus.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=None)
        KieliPainotus.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=None)
        Varhaiskasvatussuhde.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=None)
        Tyoskentelypaikka.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=None)
        toimipaikka.paattymis_pvm = yesterday
        toimipaikka.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TO003", "KP003", "TP021", "TP022"])

        # Set paattymis_pvm of painotus, vakasuhde, and tyoskentelypaikka objects to be tomorrow
        ToiminnallinenPainotus.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=tomorrow)
        KieliPainotus.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=tomorrow)
        Varhaiskasvatussuhde.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=tomorrow)
        Tyoskentelypaikka.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=tomorrow)
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TO002", "KP002", "TP021", "TP022"])

        toimipaikka.paattymis_pvm = today
        toimipaikka.save()
        ToiminnallinenPainotus.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=today)
        KieliPainotus.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=today)
        Varhaiskasvatussuhde.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=today)
        Tyoskentelypaikka.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=today)

        # Remove tyoskentelypaikat when Toimipaikka is active
        toimipaikka.tyoskentelypaikat.all().delete()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TP023"])

        # Set varhaiskasvatuspaikat to 0 when there are active Varhaiskasvatussuhde objects
        Varhaiskasvatussuhde.objects.filter(toimipaikka=toimipaikka).update(paattymis_pvm=tomorrow)
        toimipaikka.varhaiskasvatuspaikat = 0
        toimipaikka.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["TP020", "TP021"])

    def test_api_error_report_organisaatio_no_errors(self):
        organisaatio = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        client = SetUpTestClient("tester10").client()
        resp_empty = client.get(f"/api/v1/vakajarjestajat/{organisaatio.id}/error-report-organisaatio/")
        assert_status_code(resp_empty, status.HTTP_200_OK)
        self.assertEqual(json.loads(resp_empty.content)["count"], 0)

    def test_api_error_report_organisaatio_no_permissions(self):
        organisaatio = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        url = f"/api/v1/vakajarjestajat/{organisaatio.id}/error-report-organisaatio/"

        # No permissions to Organisaatio
        client_no_permissions_1 = SetUpTestClient("tester10").client()
        resp_no_permissions_1 = client_no_permissions_1.get(url)
        assert_status_code(resp_no_permissions_1, status.HTTP_404_NOT_FOUND)

        # No permissions to correct groups
        client_no_permissions_2 = SetUpTestClient("henkilosto_tallentaja_93957375488").client()
        resp_no_permissions_2 = client_no_permissions_2.get(url)
        assert_status_code(resp_no_permissions_2, status.HTTP_404_NOT_FOUND)

    def test_api_error_report_organisaatio(self):
        organisaatio = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        url = f"/api/v1/vakajarjestajat/{organisaatio.id}/error-report-organisaatio/"
        client = SetUpTestClient("tester10").client()

        # No sahkopostiosoite
        organisaatio.sahkopostiosoite = ""
        organisaatio.save()
        resp = client.get(url)
        self._verify_error_report_result(resp, ["VJ010"])

    def _verify_error_report_result(self, response, error_code_list):
        assert_status_code(response, status.HTTP_200_OK)
        response_json = json.loads(response.content)

        if len(error_code_list) > 0 and not isinstance(error_code_list[0], list):
            error_code_list = [error_code_list]

        self.assertEqual(len(response_json["results"]), len(error_code_list))

        for index, error_codes in enumerate(error_code_list):
            self.assertEqual(len(response_json["results"][index]["errors"]), len(error_codes))
            response_string = response.content.decode("utf-8")
            for error_code in error_codes:
                self.assertIn(error_code, response_string)

    def test_api_tiedonsiirto(self):
        client = SetUpTestClient("tester2").client()

        vakasuhde_json = json.loads(client.get("/api/v1/varhaiskasvatussuhteet/").content)["results"][0]
        vakasuhde_json["paattymis_pvm"] = None
        client.put(
            f'/api/v1/varhaiskasvatussuhteet/{vakasuhde_json["id"]}/', json.dumps(vakasuhde_json), content_type="application/json"
        )

        # Must use vakajarjestajat filter if not admin or oph user
        resp_1 = client.get("/api/reporting/v1/tiedonsiirto/")
        assert_status_code(resp_1, status.HTTP_200_OK)
        self.assertEqual(0, len(json.loads(resp_1.content)["results"]))

        resp_2 = client.get("/api/reporting/v1/tiedonsiirto/?vakajarjestajat=1")
        assert_status_code(resp_2, status.HTTP_200_OK)
        self.assertEqual(1, len(json.loads(resp_2.content)["results"]))

        other_organization = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.93957375488")
        reporting_permission_groups = user_permission_groups_in_organization(
            User.objects.get(username="tester2"),
            other_organization.organisaatio_oid,
            [Z4_CasKayttoOikeudet.RAPORTTIEN_KATSELIJA],
        )
        self.assertFalse(reporting_permission_groups.exists())
        other_request_log = Z6_RequestLog.objects.create(
            request_url="/api/v1/other-organization/",
            request_method="GET",
            response_code=status.HTTP_200_OK,
            vakajarjestaja=other_organization,
            user=User.objects.get(username="tester2"),
        )
        resp_other = client.get(f"/api/reporting/v1/tiedonsiirto/?vakajarjestajat={other_organization.id}")
        assert_status_code(resp_other, status.HTTP_200_OK)
        self.assertEqual(0, len(json.loads(resp_other.content)["results"]))

        resp_other_summary = client.get(f"/api/reporting/v1/tiedonsiirto/yhteenveto/?vakajarjestajat={other_organization.id}")
        assert_status_code(resp_other_summary, status.HTTP_200_OK)
        self.assertEqual(0, len(json.loads(resp_other_summary.content)["results"]))

        oph_user = User.objects.create_user(username="oph-reporting-user")
        oph_group, _ = Group.objects.get_or_create(name=get_oph_yllapitaja_group_name())
        oph_user.groups.add(oph_group)
        oph_client = SetUpTestClient(oph_user.username).client()

        resp_oph = oph_client.get(f"/api/reporting/v1/tiedonsiirto/?vakajarjestajat={other_organization.id}")
        assert_status_code(resp_oph, status.HTTP_200_OK)
        self.assertEqual(
            [other_request_log.request_url],
            [result["request_url"] for result in json.loads(resp_oph.content)["results"]],
        )

        resp_oph_summary = oph_client.get(f"/api/reporting/v1/tiedonsiirto/yhteenveto/?vakajarjestajat={other_organization.id}")
        assert_status_code(resp_oph_summary, status.HTTP_200_OK)
        self.assertEqual(1, len(json.loads(resp_oph_summary.content)["results"]))
        self.assertEqual(1, json.loads(resp_oph_summary.content)["results"][0]["successful"])
        self.assertEqual(0, json.loads(resp_oph_summary.content)["results"][0]["unsuccessful"])

    def test_api_tiedonsiirto_admin(self):
        client = SetUpTestClient("credadmin").client()
        client.delete("/api/henkilosto/v1/tyontekijat/1/")

        resp = client.get("/api/reporting/v1/tiedonsiirto/")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(1, len(json.loads(resp.content)["results"]))

    def test_tiedonsiirto_yhteenveto(self):
        client = SetUpTestClient("tester2").client()
        client.delete("/api/v1/varhaiskasvatussuhteet/1/")

        resp = client.get("/api/reporting/v1/tiedonsiirto/yhteenveto/?vakajarjestajat=1")
        assert_status_code(resp, status.HTTP_200_OK)

        accepted_response = {
            "date": datetime.date.today().strftime("%Y-%m-%d"),
            "successful": 0,
            "unsuccessful": 1,
            "user_id": User.objects.get(username="tester2").id,
            "username": "tester2",
        }
        self.assertDictEqual(json.loads(resp.content)["results"][0], accepted_response)

    def test_valssi_organisaatiot(self):
        create_dict = {
            "nimi": "Testiorganisaatio",
            "y_tunnus": "1200570-7",
            "organisaatio_oid": "1.2.246.562.10.34683023123",
            "kunta_koodi": "091",
            "sahkopostiosoite": "organization@domain.com",
            "kayntiosoite": "Testerkatu 2",
            "kayntiosoite_postinumero": "00100",
            "kayntiosoite_postitoimipaikka": "Helsinki",
            "postiosoite": "Testerkatu 2",
            "postitoimipaikka": "Helsinki",
            "postinumero": "00100",
            "puhelinnumero": "+358501231234",
            "yritysmuoto": "41",
            "alkamis_pvm": "2022-03-01",
            "paattymis_pvm": None,
            "integraatio_organisaatio": [],
        }
        patch_dict = {"sahkopostiosoite": "organization1@domain.com"}
        _test_simple_historical_api(
            self,
            "karvi_luovutuspalvelu",
            karvi_headers,
            Organisaatio,
            "valssi/organisaatiot",
            "/api/v1/vakajarjestajat/",
            create_dict,
            patch_dict,
        )

    def test_valssi_toimipaikat(self):
        create_dict = {
            "vakajarjestaja_id": 1,
            "organisaatio_oid": "1.2.246.562.10.9395737541234",
            "nimi": "Testila",
            "kunta_koodi": "091",
            "puhelinnumero": "+35892323234",
            "kayntiosoite": "Testerkatu 2",
            "kayntiosoite_postinumero": "00001",
            "kayntiosoite_postitoimipaikka": "Testilä",
            "postiosoite": "Testerkatu 2",
            "postitoimipaikka": "Testilä",
            "postinumero": "00001",
            "sahkopostiosoite": "hel1234@helsinki.fi",
            "kasvatusopillinen_jarjestelma_koodi": "kj03",
            "toimintamuoto_koodi": "tm01",
            "toimintakieli_koodi": ["FI"],
            "jarjestamismuoto_koodi": ["jm01", "jm03"],
            "varhaiskasvatuspaikat": 1000,
            "alkamis_pvm": "2018-01-01",
            "paattymis_pvm": None,
            "lahdejarjestelma": "1",
        }
        patch_dict = {
            "toimintamuoto_koodi": "tm02",
            "jarjestamismuoto_koodi": ["jm01", "jm02", "jm03"],
        }
        _test_simple_historical_api(
            self,
            "karvi_luovutuspalvelu",
            karvi_headers,
            Toimipaikka,
            "valssi/toimipaikat",
            "/api/v1/toimipaikat/",
            create_dict,
            patch_dict,
        )

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2022-08-01")
    def test_valssi_taustatiedot(self):
        client = SetUpTestClient("karvi_luovutuspalvelu").client()

        oid = "1.2.246.562.10.93957375488"
        organisaatio = Organisaatio.objects.get(organisaatio_oid=oid)

        resp_accepted = {
            "id": organisaatio.id,
            "organisaatio_oid": oid,
            "toimipaikat": {
                "total": 4,
                "toimintamuodot": {
                    "tm01": {"total": 2, "jm01": 0, "jm02": 1, "jm03": 1, "jm04": 1, "jm05": 2},
                    "tm02": {"total": 0, "jm01": 0, "jm02": 0, "jm03": 0, "jm04": 0, "jm05": 0},
                    "tm03": {"total": 2, "jm01": 0, "jm02": 1, "jm03": 2, "jm04": 2, "jm05": 1},
                },
            },
            "lapset_voimassa": 5,
            "tyontekijat": {
                "total": 0,
                "tehtavanimikkeet": {
                    "39407": 0,
                    "41712": 0,
                    "43525": 0,
                    "64212": 0,
                    "77826": 0,
                    "81787": 0,
                    "84053": 0,
                    "84724": 0,
                },
                "tehtavanimikkeet_kelpoiset": {
                    "39407": 0,
                    "41712": 0,
                    "43525": 0,
                    "64212": 0,
                    "77826": 0,
                    "81787": 0,
                    "84053": 0,
                    "84724": 0,
                },
            },
            "taydennyskoulutukset": {
                "tehtavanimikkeet": {
                    "39407": 0,
                    "41712": 0,
                    "43525": 0,
                    "64212": 0,
                    "77826": 0,
                    "81787": 0,
                    "84053": 0,
                    "84724": 0,
                },
                "koulutuspaivat": "0.0",
                "tehtavanimikkeet_koulutuspaivat": {
                    "39407": "0.0",
                    "41712": "0.0",
                    "43525": "0.0",
                    "64212": "0.0",
                    "77826": "0.0",
                    "81787": "0.0",
                    "84053": "0.0",
                    "84724": "0.0",
                },
            },
            "tuen_tiedot": None,
        }
        resp = client.get(f"/api/reporting/v1/valssi/organisaatiot/{oid}/taustatiedot/", **karvi_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertDictEqual(json.loads(resp.content), resp_accepted)

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2022-08-01")
    def test_valssi_taustatiedot_extra(self):
        client = SetUpTestClient("karvi_luovutuspalvelu").client()
        client_modify = SetUpTestClient("tyontekija_tallentaja").client()
        client_modify_2 = SetUpTestClient("taydennyskoulutus_tallentaja").client()

        oid = "1.2.246.562.10.34683023489"
        url = f"/api/reporting/v1/valssi/organisaatiot/{oid}/taustatiedot/"

        tyoskentelypaikka = {
            "toimipaikka_oid": "1.2.246.562.10.9395737548815",
            "palvelussuhde_tunniste": "testing-palvelussuhde2-2",
            "alkamis_pvm": "2020-09-20",
            "paattymis_pvm": "2024-09-20",
            "tehtavanimike_koodi": "77826",
            "kelpoisuus_kytkin": True,
            "kiertava_tyontekija_kytkin": False,
            "lahdejarjestelma": "1",
            "tunniste": "testing-tyoskentelypaikka2-2",
        }
        assert_status_code(
            client_modify.post("/api/henkilosto/v1/tyoskentelypaikat/", tyoskentelypaikka), status.HTTP_201_CREATED
        )
        assert_status_code(
            client_modify_2.patch(
                "/api/henkilosto/v1/taydennyskoulutukset/1:testing-taydennyskoulutus2/", {"suoritus_pvm": "2022-04-01"}
            ),
            status.HTTP_200_OK,
        )

        resp = client.get(url, **karvi_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result = json.loads(resp.content)
        self.assertEqual(result["tyontekijat"]["total"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["77826"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["koulutuspaivat"], "1.5")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["77826"], "1.5")

        assert_status_code(
            client_modify.patch(
                "/api/henkilosto/v1/tyoskentelypaikat/1:testing-tyoskentelypaikka2-2/", {"tehtavanimike_koodi": "39407"}
            ),
            status.HTTP_200_OK,
        )
        taydennyskoulutus_patch = {
            "taydennyskoulutus_tyontekijat_add": [
                {"lahdejarjestelma": "1", "tunniste": "testing-tyontekija2", "tehtavanimike_koodi": "39407"}
            ]
        }
        assert_status_code(
            client_modify_2.patch(
                "/api/henkilosto/v1/taydennyskoulutukset/1:testing-taydennyskoulutus2/",
                json.dumps(taydennyskoulutus_patch),
                content_type="application/json",
            ),
            status.HTTP_200_OK,
        )

        resp = client.get(url, **karvi_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result = json.loads(resp.content)
        self.assertEqual(result["tyontekijat"]["total"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["77826"], 0)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["39407"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["39407"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["koulutuspaivat"], "1.5")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["77826"], "1.5")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["39407"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["39407"], "1.5")

        assert_status_code(
            client_modify.patch(
                "/api/henkilosto/v1/pidemmatpoissaolot/1:testing-pidempipoissaolo1/", {"alkamis_pvm": "2022-01-01"}
            ),
            status.HTTP_200_OK,
        )

        resp = client.get(url, **karvi_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result = json.loads(resp.content)
        self.assertEqual(result["tyontekijat"]["total"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["77826"], 0)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["39407"], 0)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["39407"], 0)
        self.assertEqual(result["taydennyskoulutukset"]["koulutuspaivat"], "1.5")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["77826"], "1.5")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["39407"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["39407"], "1.5")

        assert_status_code(
            client_modify.patch(
                "/api/henkilosto/v1/tyoskentelypaikat/1:testing-tyoskentelypaikka1/", {"paattymis_pvm": "2023-01-01"}
            ),
            status.HTTP_200_OK,
        )
        assert_status_code(
            client_modify.patch(
                "/api/henkilosto/v1/tyoskentelypaikat/1:testing-tyoskentelypaikka1-1/", {"paattymis_pvm": "2023-01-01"}
            ),
            status.HTTP_200_OK,
        )
        assert_status_code(
            client_modify.patch(
                "/api/henkilosto/v1/tyoskentelypaikat/1:testing-tyoskentelypaikka2/", {"paattymis_pvm": "2023-01-01"}
            ),
            status.HTTP_200_OK,
        )
        assert_status_code(
            client_modify.patch(
                "/api/henkilosto/v1/pidemmatpoissaolot/1:testing-pidempipoissaolo1/", {"alkamis_pvm": "2024-01-01"}
            ),
            status.HTTP_200_OK,
        )
        assert_status_code(
            client_modify_2.patch(
                "/api/henkilosto/v1/taydennyskoulutukset/1:testing-taydennyskoulutus1/", {"suoritus_pvm": "2022-04-01"}
            ),
            status.HTTP_200_OK,
        )

        resp = client.get(url, **karvi_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result = json.loads(resp.content)
        self.assertEqual(result["tyontekijat"]["total"], 2)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["77826"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["77826"], 0)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["39407"], 2)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["39407"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet"]["64212"], 1)
        self.assertEqual(result["tyontekijat"]["tehtavanimikkeet_kelpoiset"]["64212"], 0)
        self.assertEqual(result["taydennyskoulutukset"]["koulutuspaivat"], "3.0")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["77826"], 2)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["77826"], "3.0")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["39407"], 2)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["39407"], "3.0")
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet"]["64212"], 1)
        self.assertEqual(result["taydennyskoulutukset"]["tehtavanimikkeet_koulutuspaivat"]["64212"], "1.5")

    @mock_date_decorator_factory("varda.viewsets_reporting.datetime", "2022-08-01")
    def test_valssi_tyontekijat(self):
        client = SetUpTestClient("karvi_luovutuspalvelu").client()
        client_henkilosto = SetUpTestClient("tester11").client()

        oid = "1.2.246.562.10.9625978384762"

        # In response kelpoisuus_kytkin for this tehtavanimike should be True
        tyoskentelypaikka = {
            "palvelussuhde_tunniste": "testing-palvelussuhde7",
            "toimipaikka_oid": oid,
            "alkamis_pvm": "2022-01-02",
            "tehtavanimike_koodi": "43525",
            "kelpoisuus_kytkin": False,
            "kiertava_tyontekija_kytkin": False,
            "lahdejarjestelma": "1",
        }
        assert_status_code(
            client_henkilosto.post("/api/henkilosto/v1/tyoskentelypaikat/", tyoskentelypaikka), status.HTTP_201_CREATED
        )

        # Another active Tyoskentelypaikka with a different tehtavanimike_koodi
        tyoskentelypaikka_active = {**tyoskentelypaikka, "tehtavanimike_koodi": "64212"}
        assert_status_code(
            client_henkilosto.post("/api/henkilosto/v1/tyoskentelypaikat/", tyoskentelypaikka_active), status.HTTP_201_CREATED
        )

        # This inactive Tyoskentelypaikka should not be in the response
        tyoskentelypaikka_inactive = {
            **tyoskentelypaikka,
            "tehtavanimike_koodi": "39407",
            "alkamis_pvm": "2021-01-01",
            "paattymis_pvm": "2021-05-01",
        }
        assert_status_code(
            client_henkilosto.post("/api/henkilosto/v1/tyoskentelypaikat/", tyoskentelypaikka_inactive), status.HTTP_201_CREATED
        )

        for identifier in [oid, Toimipaikka.objects.get(organisaatio_oid=oid).id]:
            resp = client.get(f"/api/reporting/v1/valssi/toimipaikat/{identifier}/tyontekijat/", **karvi_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            resp_json = json.loads(resp.content)
            self.assertEqual(resp_json["count"], 1)

            result = resp_json["results"][0]
            tyontekija = Tyontekija.objects.get(tunniste="testing-tyontekija7")
            self.assertEqual(result["id"], tyontekija.id)
            self.assertTrue("sahkopostiosoite" in result)
            self.assertListEqual(result["tutkinnot"], ["321901"])
            self.assertListEqual(
                result["tehtavanimikkeet"],
                [
                    {"tehtavanimike_koodi": "43525", "kelpoisuus_kytkin": True},
                    {"tehtavanimike_koodi": "64212", "kelpoisuus_kytkin": False},
                ],
            )

    def test_valssi_no_permissions(self):
        client = SetUpTestClient("kela_luovutuspalvelu").client()
        for url in [
            "/api/reporting/v1/valssi/toimipaikat/1/tyontekijat/",
            "/api/reporting/v1/valssi/organisaatiot/1/taustatiedot/",
        ]:
            resp = client.get(url, **kela_headers)
            assert_status_code(resp, status.HTTP_403_FORBIDDEN)
            assert_validation_error(resp, "errors", "PE006", "User does not have permission to perform this action.")

    def test_vipunen_organisaatiot(self):
        create_dict = {
            "nimi": "Testiorganisaatio",
            "y_tunnus": "1200570-7",
            "organisaatio_oid": "1.2.246.562.10.34683023123",
            "kunta_koodi": "091",
            "sahkopostiosoite": "organization@domain.com",
            "kayntiosoite": "Testerkatu 2",
            "kayntiosoite_postinumero": "00100",
            "kayntiosoite_postitoimipaikka": "Helsinki",
            "postiosoite": "Testerkatu 2",
            "postitoimipaikka": "Helsinki",
            "postinumero": "00100",
            "puhelinnumero": "+358501231234",
            "yritysmuoto": "41",
            "alkamis_pvm": "2022-03-01",
            "paattymis_pvm": None,
            "integraatio_organisaatio": [],
        }
        patch_dict = {"ytjkieli": "EN"}
        _test_simple_historical_api(
            self, "oph_luovutuspalvelu", oph_headers, Organisaatio, "vipunen/organisaatiot", None, create_dict, patch_dict
        )

    def test_vipunen_toimipaikat(self):
        create_dict = {
            "vakajarjestaja_id": 1,
            "organisaatio_oid": "1.2.246.562.10.9395737541234",
            "nimi": "Testila",
            "kunta_koodi": "091",
            "puhelinnumero": "+35892323234",
            "kayntiosoite": "Testerkatu 2",
            "kayntiosoite_postinumero": "00001",
            "kayntiosoite_postitoimipaikka": "Testilä",
            "postiosoite": "Testerkatu 2",
            "postitoimipaikka": "Testilä",
            "postinumero": "00001",
            "sahkopostiosoite": "hel1234@helsinki.fi",
            "kasvatusopillinen_jarjestelma_koodi": "kj03",
            "toimintamuoto_koodi": "tm01",
            "toimintakieli_koodi": ["FI"],
            "jarjestamismuoto_koodi": ["jm01", "jm03"],
            "varhaiskasvatuspaikat": 1000,
            "alkamis_pvm": "2018-01-01",
            "paattymis_pvm": None,
            "lahdejarjestelma": "1",
        }
        patch_dict = {"toimintamuoto_koodi": "tm02", "alkamis_pvm": "2022-03-02"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            Toimipaikka,
            "vipunen/toimipaikat",
            "/api/v1/toimipaikat/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_tilapainen_henkilosto(self):
        create_dict = {
            "vakajarjestaja_id": 1,
            "kuukausi": "2020-11-01",
            "tuntimaara": 47.53,
            "tyontekijamaara": 5,
            "lahdejarjestelma": "1",
        }
        patch_dict = {
            "tyontekijamaara": 50,
        }
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            VuokrattuHenkilosto,
            "vipunen/vuokrattu-henkilosto",
            "/api/henkilosto/v1/tilapainen-henkilosto/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_toiminnalliset_painotukset(self):
        create_dict = {
            "toimipaikka_id": 1,
            "toimintapainotus_koodi": "tp02",
            "alkamis_pvm": "2022-01-01",
            "paattymis_pvm": None,
            "lahdejarjestelma": "1",
        }
        patch_dict = {"paattymis_pvm": "2022-03-02"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            ToiminnallinenPainotus,
            "vipunen/toiminnallisetpainotukset",
            "/api/v1/toiminnallisetpainotukset/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_kielipainotukset(self):
        create_dict = {
            "toimipaikka_id": 1,
            "kielipainotus_koodi": "fi",
            "kielipainotustyyppi_koodi": "KI01",
            "alkamis_pvm": "2022-01-01",
            "paattymis_pvm": None,
            "lahdejarjestelma": "1",
        }
        patch_dict = {"paattymis_pvm": "2022-03-02"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            KieliPainotus,
            "vipunen/kielipainotukset",
            "/api/v1/kielipainotukset/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_lapset(self):
        create_dict = {"henkilo_id": 1, "vakatoimija_id": 1, "lahdejarjestelma": "1"}
        patch_dict = {"henkilo_id": 2}
        _test_simple_historical_api(
            self, "oph_luovutuspalvelu", oph_headers, Lapsi, "vipunen/lapset", None, create_dict, patch_dict
        )

    def test_vipunen_varhaiskasvatuspaatokset(self):
        lapsi_id = Lapsi.objects.get(tunniste="testing-lapsi1").id
        create_dict = {
            "lapsi_id": lapsi_id,
            "tuntimaara_viikossa": 40,
            "jarjestamismuoto_koodi": "jm04",
            "hakemus_pvm": "2018-09-15",
            "alkamis_pvm": "2018-10-20",
            "vuorohoito_kytkin": False,
            "paivittainen_vaka_kytkin": True,
            "kokopaivainen_vaka_kytkin": True,
            "tilapainen_vaka_kytkin": False,
            "lahdejarjestelma": "1",
        }
        patch_dict = {"alkamis_pvm": "2020-10-20", "paattymis_pvm": "2022-03-03"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            Varhaiskasvatuspaatos,
            "vipunen/varhaiskasvatuspaatokset",
            "/api/v1/varhaiskasvatuspaatokset/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_varhaiskasvatussuhteet(self):
        vakapaatos_id = Varhaiskasvatuspaatos.objects.get(tunniste="testing-varhaiskasvatuspaatos1").id
        toimipaikka_id = Toimipaikka.objects.get(organisaatio_oid="1.2.246.562.10.9395737548810").id
        create_dict = {
            "varhaiskasvatuspaatos_id": vakapaatos_id,
            "toimipaikka_id": toimipaikka_id,
            "alkamis_pvm": "2018-10-20",
            "paattymis_pvm": "2021-01-01",
            "lahdejarjestelma": "1",
        }
        patch_dict = {"paattymis_pvm": "2021-01-02"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            Varhaiskasvatussuhde,
            "vipunen/varhaiskasvatussuhteet",
            "/api/v1/varhaiskasvatussuhteet/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_maksutiedot(self):
        create_dict = {
            "huoltajat": [{"henkilotunnus": "120386-109V", "etunimet": "Pertti", "sukunimi": "Virtanen"}],
            "lapsi": "/api/v1/lapset/3/",
            "maksun_peruste_koodi": "mp02",
            "palveluseteli_arvo": 120,
            "asiakasmaksu": 0,
            "perheen_koko": 2,
            "alkamis_pvm": "2023-01-01",
            "paattymis_pvm": "2023-06-01",
            "lahdejarjestelma": "1",
        }
        patch_dict = {"paattymis_pvm": "2023-12-31"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            Maksutieto,
            "vipunen/maksutiedot",
            "/api/v1/maksutiedot/",
            create_dict,
            patch_dict,
            use_api_to_create=True,
            use_api_to_delete=True,
        )

    def test_vipunen_tyontekijat(self):
        create_dict = {"henkilo_id": 1, "vakajarjestaja_id": 1, "lahdejarjestelma": "1"}
        patch_dict = {"henkilo_id": 2}
        _test_simple_historical_api(
            self, "oph_luovutuspalvelu", oph_headers, Tyontekija, "vipunen/tyontekijat", None, create_dict, patch_dict
        )

    def test_vipunen_tutkinnot(self):
        create_dict = {"henkilo_id": 1, "vakajarjestaja_id": 1, "tutkinto_koodi": "321901"}
        patch_dict = {"tutkinto_koodi": "003"}
        _test_simple_historical_api(
            self, "oph_luovutuspalvelu", oph_headers, Tutkinto, "vipunen/tutkinnot", None, create_dict, patch_dict
        )

    def test_vipunen_palvelussuhteet(self):
        tyontekija_id = Tyontekija.objects.get(tunniste="testing-tyontekija1").id
        create_dict = {
            "tyontekija_id": tyontekija_id,
            "tyosuhde_koodi": "1",
            "tyoaika_koodi": "1",
            "tutkinto_koodi": "321901",
            "tyoaika_viikossa": "38.73",
            "alkamis_pvm": "2020-03-01",
            "paattymis_pvm": "2020-09-01",
            "lahdejarjestelma": "1",
        }
        patch_dict = {"tyoaika_viikossa": "40.12", "tyoaika_koodi": "2"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            Palvelussuhde,
            "vipunen/palvelussuhteet",
            "/api/henkilosto/v1/palvelussuhteet/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_tyoskentelypaikat(self):
        palvelussuhde_id = Palvelussuhde.objects.get(tunniste="testing-palvelussuhde2").id
        toimipaikka_id = Toimipaikka.objects.get(organisaatio_oid="1.2.246.562.10.9395737548815").id
        create_dict = {
            "palvelussuhde_id": palvelussuhde_id,
            "toimipaikka_id": toimipaikka_id,
            "alkamis_pvm": "2020-03-01",
            "paattymis_pvm": "2020-09-02",
            "tehtavanimike_koodi": "39407",
            "kelpoisuus_kytkin": True,
            "kiertava_tyontekija_kytkin": False,
            "lahdejarjestelma": "1",
        }
        patch_dict = {"alkamis_pvm": "2020-04-01", "kelpoisuus_kytkin": False}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            Tyoskentelypaikka,
            "vipunen/tyoskentelypaikat",
            "/api/henkilosto/v1/tyoskentelypaikat/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_pidemmatpoissaolot(self):
        palvelussuhde_id = Palvelussuhde.objects.get(tunniste="testing-palvelussuhde2-2").id
        create_dict = {
            "palvelussuhde_id": palvelussuhde_id,
            "alkamis_pvm": "2022-01-01",
            "paattymis_pvm": "2023-01-01",
            "lahdejarjestelma": "1",
        }
        patch_dict = {"paattymis_pvm": "2022-12-31"}
        _test_simple_historical_api(
            self,
            "oph_luovutuspalvelu",
            oph_headers,
            PidempiPoissaolo,
            "vipunen/pidemmatpoissaolot",
            "/api/henkilosto/v1/pidemmatpoissaolot/",
            create_dict,
            patch_dict,
        )

    def test_vipunen_tuentiedot(self):
        client = SetUpTestClient("oph_luovutuspalvelu").client()

        url = "/api/reporting/v1/vipunen/tuentiedot/"

        resp = client.get(url, **oph_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(resp.json(), [])

        vakajarjestaja = Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385")
        Tukipaatos.objects.create(
            vakajarjestaja=vakajarjestaja,
            paatosmaara=5,
            yksityinen_jarjestaja=False,
            ikaryhma_koodi="IR01",
            tuentaso_koodi="TT01",
            tilastointi_pvm=datetime.date(year=2024, month=12, day=31),
        )

        resp = client.get(url, **oph_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(len(resp.json()), 1)
        self.assertEqual(resp.json()[0]["organisaatio_oid"], vakajarjestaja.organisaatio_oid)
        tuen_tiedot = resp.json()[0]["tuen_tiedot"]
        self.assertEqual(tuen_tiedot["tilastointi_pvm"], "2024-12-31")
        self.assertEqual(tuen_tiedot["kunnallinen"]["tuen_tasot"]["TT01"]["ikaryhmat"]["IR01"], 5)
        self.assertEqual(tuen_tiedot["kunnallinen"]["tuen_tasot"]["TT01"]["ikaryhmat"]["IR02"], 0)
        self.assertEqual(tuen_tiedot["yksityinen"]["tuen_tasot"]["TT01"]["ikaryhmat"]["IR01"], 0)
        self.assertEqual(tuen_tiedot["yksityinen"]["tuen_tasot"]["TT02"]["ikaryhmat"]["IR02"], 0)

    def test_vipunen_tuentiedot_multiple_organisaatiot(self):
        client = SetUpTestClient("oph_luovutuspalvelu").client()
        url = "/api/reporting/v1/vipunen/tuentiedot/"
        tilastointi_pvm = datetime.date(year=2024, month=12, day=31)
        tukipaatos_list = [
            ("1.2.246.562.10.57294396385", False, "TT01", "IR01", 5),
            ("1.2.246.562.10.57294396385", True, "TT02", "IR03", 2),
            ("1.2.246.562.10.34683023489", False, "TT03", "IR02", 7),
            ("1.2.246.562.10.34683023489", True, "TT01", "IR01", 1),
        ]
        for organisaatio_oid, yksityinen_jarjestaja, tuentaso_koodi, ikaryhma_koodi, paatosmaara in tukipaatos_list:
            Tukipaatos.objects.create(
                vakajarjestaja=Organisaatio.objects.get(organisaatio_oid=organisaatio_oid),
                paatosmaara=paatosmaara,
                yksityinen_jarjestaja=yksityinen_jarjestaja,
                ikaryhma_koodi=ikaryhma_koodi,
                tuentaso_koodi=tuentaso_koodi,
                tilastointi_pvm=tilastointi_pvm,
            )
        # Older tilastointi_pvm is not included
        Tukipaatos.objects.create(
            vakajarjestaja=Organisaatio.objects.get(organisaatio_oid="1.2.246.562.10.57294396385"),
            paatosmaara=9,
            ikaryhma_koodi="IR02",
            tuentaso_koodi="TT02",
            tilastointi_pvm=datetime.date(year=2023, month=12, day=31),
        )

        resp = client.get(url, **oph_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        result = {organisaatio["organisaatio_oid"]: organisaatio["tuen_tiedot"] for organisaatio in resp.json()}
        self.assertEqual(len(resp.json()), 2)
        self.assertCountEqual(result.keys(), ["1.2.246.562.10.57294396385", "1.2.246.562.10.34683023489"])
        for organisaatio_oid, tuen_tiedot in result.items():
            self.assertEqual(tuen_tiedot["tilastointi_pvm"], "2024-12-31")
            for jarjestaja in ("kunnallinen", "yksityinen"):
                tuen_tasot = tuen_tiedot[jarjestaja]["tuen_tasot"]
                self.assertCountEqual(tuen_tasot.keys(), ["TT01", "TT02", "TT03"])
                for tuentaso_koodi, tuentaso in tuen_tasot.items():
                    self.assertCountEqual(tuentaso["ikaryhmat"].keys(), ["IR01", "IR02", "IR03", "IR04", "IR05"])
                    for ikaryhma_koodi, paatosmaara in tuentaso["ikaryhmat"].items():
                        expected = next(
                            (
                                tukipaatos[4]
                                for tukipaatos in tukipaatos_list
                                if tukipaatos[:4]
                                == (organisaatio_oid, jarjestaja == "yksityinen", tuentaso_koodi, ikaryhma_koodi)
                            ),
                            0,
                        )
                        self.assertEqual(paatosmaara, expected, (organisaatio_oid, jarjestaja, tuentaso_koodi, ikaryhma_koodi))

    def test_vipunen_tuentiedot_no_permissions(self):
        url = "/api/reporting/v1/vipunen/tuentiedot/"
        for username, headers in (("tester", {}), ("oph_luovutuspalvelu", {}), ("kela_luovutuspalvelu", kela_headers)):
            with self.subTest(username=username):
                resp = SetUpTestClient(username).client().get(url, **headers)
                assert_status_code(resp, status.HTTP_403_FORBIDDEN)

    def test_vipunen_taydennyskoulutukset(self):
        client = SetUpTestClient("oph_luovutuspalvelu").client()
        mock_admin_user("tester2")
        client_admin = SetUpTestClient("tester2").client()

        object_count_tk = Taydennyskoulutus.objects.all().count()
        object_count_tk_ty = TaydennyskoulutusTyontekija.objects.all().count()

        base_url_tk = "/api/reporting/v1/vipunen/taydennyskoulutukset/"
        base_url_tk_ty = "/api/reporting/v1/vipunen/taydennyskoulutus-tyontekijat/"

        resp = client.get(base_url_tk, **oph_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(len(json.loads(resp.content)["results"]), object_count_tk)

        resp = client.get(base_url_tk_ty, **oph_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(len(json.loads(resp.content)["results"]), object_count_tk_ty)

        datetime_gt = _get_iso_datetime_now()
        # Wait for 0.1 seconds so database action happens after datetime_gt
        time.sleep(0.1)
        create_dict = {
            "taydennyskoulutus_tyontekijat": [
                {"lahdejarjestelma": "1", "tunniste": "testing-tyontekija5", "tehtavanimike_koodi": "77826"}
            ],
            "nimi": "Testikoulutus",
            "suoritus_pvm": "2023-03-01",
            "koulutuspaivia": "1.5",
            "lahdejarjestelma": "1",
        }
        resp = client_admin.post(
            "/api/henkilosto/v1/taydennyskoulutukset/", json.dumps(create_dict), content_type="application/json"
        )
        assert_status_code(resp, status.HTTP_201_CREATED)
        object_instance_tk = Taydennyskoulutus.objects.get(id=json.loads(resp.content)["id"])
        object_id_tk = object_instance_tk.id
        object_instance_tk_ty = TaydennyskoulutusTyontekija.objects.get(taydennyskoulutus_id=object_id_tk)
        object_id_tk_ty = object_instance_tk_ty.id
        datetime_lte = _get_iso_datetime_now()

        resp = client.get(f"{base_url_tk}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk, ChangeType.CREATED.value)
        resp = client.get(f"{base_url_tk_ty}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk_ty, ChangeType.CREATED.value)

        datetime_gt_2 = _get_iso_datetime_now()
        # Wait for 0.1 seconds so database action happens after datetime_gt
        time.sleep(0.1)
        patch_dict = {
            "taydennyskoulutus_tyontekijat_add": [
                {"lahdejarjestelma": "1", "tunniste": "testing-tyontekija5", "tehtavanimike_koodi": "43525"}
            ],
            "taydennyskoulutus_tyontekijat_remove": [
                {"lahdejarjestelma": "1", "tunniste": "testing-tyontekija5", "tehtavanimike_koodi": "77826"}
            ],
            "koulutuspaivia": "3.5",
        }
        assert_status_code(
            client_admin.patch(
                f"/api/henkilosto/v1/taydennyskoulutukset/{object_id_tk}/",
                json.dumps(patch_dict),
                content_type="application/json",
            ),
            status.HTTP_200_OK,
        )
        datetime_lte_2 = _get_iso_datetime_now()

        resp = client.get(f"{base_url_tk}?datetime_gt={datetime_gt_2}&datetime_lte={datetime_lte_2}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk, ChangeType.MODIFIED.value)
        self.assertEqual(json.loads(resp.content)["results"][0]["koulutuspaivia"], "3.5")

        resp = client.get(f"{base_url_tk_ty}?datetime_gt={datetime_gt_2}&datetime_lte={datetime_lte_2}", **oph_headers)
        assert_status_code(resp, status.HTTP_200_OK)
        object_instance_tk_ty_2 = TaydennyskoulutusTyontekija.objects.get(taydennyskoulutus_id=object_id_tk)
        object_id_tk_ty_2 = object_instance_tk_ty_2.id
        results = json.loads(resp.content)["results"]
        self.assertEqual(len(results), 2)
        self.assertEqual(
            {
                (
                    object_id_tk_ty,
                    ChangeType.DELETED.value,
                ),
                (
                    object_id_tk_ty_2,
                    ChangeType.CREATED.value,
                ),
            },
            {
                (
                    single_result["id"],
                    single_result["action"],
                )
                for single_result in results
            },
        )

        resp = client.get(f"{base_url_tk}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_2}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk, ChangeType.CREATED.value)
        resp = client.get(f"{base_url_tk_ty}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_2}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk_ty_2, ChangeType.CREATED.value)

        datetime_gt_3 = _get_iso_datetime_now()
        # Wait for 0.1 seconds so database action happens after datetime_gt
        time.sleep(0.1)
        assert_status_code(
            client_admin.delete(f"/api/henkilosto/v1/taydennyskoulutukset/{object_id_tk}/", patch_dict),
            status.HTTP_204_NO_CONTENT,
        )
        datetime_lte_3 = _get_iso_datetime_now()

        resp = client.get(f"{base_url_tk}?datetime_gt={datetime_gt_3}&datetime_lte={datetime_lte_3}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk, ChangeType.DELETED.value)
        resp = client.get(f"{base_url_tk_ty}?datetime_gt={datetime_gt_3}&datetime_lte={datetime_lte_3}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk_ty_2, ChangeType.DELETED.value)

        resp = client.get(f"{base_url_tk}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_2}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk, ChangeType.CREATED.value)
        resp = client.get(f"{base_url_tk_ty}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_2}", **oph_headers)
        _validate_historical_basic_single_result(self, resp, object_id_tk_ty_2, ChangeType.CREATED.value)

        for base_url in (
            base_url_tk,
            base_url_tk_ty,
        ):
            resp = client.get(f"{base_url}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_3}", **oph_headers)
            assert_status_code(resp, status.HTTP_200_OK)
            self.assertEqual(len(json.loads(resp.content)["results"]), 0)

            resp_no_permissions = SetUpTestClient("kela_luovutuspalvelu").client().get(base_url, **kela_headers)
            assert_status_code(resp_no_permissions, status.HTTP_403_FORBIDDEN)
            assert_validation_error(
                resp_no_permissions, "errors", "PE006", "User does not have permission to perform this action."
            )

    def test_vipunen_henkilot(self):
        # Henkilo changes are reflected in lapset and tyontekijat endpoints
        mock_admin_user("tester2")
        client = SetUpTestClient("tester2").client()

        henkilo_lapsi = Henkilo.objects.get(henkilo_oid="1.2.246.562.24.86012997950")
        lapsi_id_list = Lapsi.objects.filter(henkilo=henkilo_lapsi).values_list("id", flat=True)
        henkilo_tyontekija = Henkilo.objects.get(henkilo_oid="1.2.246.562.24.2431884920041")
        tyontekija_id_list = Tyontekija.objects.filter(henkilo=henkilo_tyontekija).values_list("id", flat=True)

        datetime_gt = _get_iso_datetime_now()
        # Wait for 0.1 seconds so database action happens after datetime_gt
        time.sleep(0.1)
        henkilo_lapsi.aidinkieli_koodi = "SV"
        henkilo_lapsi.save()
        henkilo_tyontekija.syntyma_pvm = "2000-01-01"
        henkilo_tyontekija.save()
        datetime_lte = _get_iso_datetime_now()

        # These changes should not be visible in the given time period
        time.sleep(0.1)
        henkilo_lapsi.aidinkieli_koodi = "EN"
        henkilo_lapsi.save()
        henkilo_tyontekija.syntyma_pvm = "2000-01-02"
        henkilo_tyontekija.save()

        resp = client.get(f"/api/reporting/v1/vipunen/lapset/?datetime_gt={datetime_gt}&datetime_lte={datetime_lte}")
        assert_status_code(resp, status.HTTP_200_OK)
        results = json.loads(resp.content)["results"]
        self.assertEqual(len(results), lapsi_id_list.count())
        for result in results:
            self.assertIn(result["id"], lapsi_id_list)
            self.assertEqual(result["aidinkieli_koodi"], "SV")

        resp = client.get(f"/api/reporting/v1/vipunen/tyontekijat/?datetime_gt={datetime_gt}&datetime_lte={datetime_lte}")
        assert_status_code(resp, status.HTTP_200_OK)
        results = json.loads(resp.content)["results"]
        self.assertEqual(len(results), tyontekija_id_list.count())
        for result in results:
            self.assertIn(result["id"], tyontekija_id_list)
            self.assertEqual(result["syntyma_pvm"], "2000-01-01")

        # Only Henkilo changes should trigger change for lapset and tyontekijat, not for example
        # changes in Varhaiskasvatuspaatos or Tyoskentelypaikka objects
        datetime_gt_2 = _get_iso_datetime_now()
        varhaiskasvatuspaatos_patch = {"paattymis_pvm": "2022-02-25"}
        assert_status_code(
            client.patch("/api/v1/varhaiskasvatuspaatokset/1:testing-varhaiskasvatuspaatos1/", varhaiskasvatuspaatos_patch),
            status.HTTP_200_OK,
        )
        tyoskentelypaikka_patch = {"tehtavanimike_koodi": "84724"}
        assert_status_code(
            client.patch("/api/henkilosto/v1/tyoskentelypaikat/1:testing-tyoskentelypaikka1/", tyoskentelypaikka_patch),
            status.HTTP_200_OK,
        )
        datetime_lte_2 = _get_iso_datetime_now()

        resp = client.get(f"/api/reporting/v1/vipunen/lapset/?datetime_gt={datetime_gt_2}&datetime_lte={datetime_lte_2}")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(len(json.loads(resp.content)["results"]), 0)

        resp = client.get(f"/api/reporting/v1/vipunen/tyontekijat/?datetime_gt={datetime_gt_2}&datetime_lte={datetime_lte_2}")
        assert_status_code(resp, status.HTTP_200_OK)
        self.assertEqual(len(json.loads(resp.content)["results"]), 0)


def _load_base_data_for_kela_success_testing():
    client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1

    henkilo = Henkilo.objects.get(henkilo_oid="1.2.246.562.24.7777777777766")
    data_henkilo = {
        "henkilotunnus": decrypt_henkilotunnus(henkilo.henkilotunnus),
        "etunimet": "Minna Maija",
        "kutsumanimi": "Maija",
        "sukunimi": "Suroinen",
    }
    resp_henkilo = client_tester2.post("/api/v1/henkilot/", data_henkilo)
    assert_status_code(resp_henkilo, 200)
    henkilo_url = json.loads(resp_henkilo.content)["url"]

    # public daycare child
    data_lapsi = {
        "henkilo": henkilo_url,
        "oma_organisaatio": "/api/v1/vakajarjestajat/1/",
        "paos_organisaatio": "/api/v1/vakajarjestajat/2/",
        "lahdejarjestelma": "1",
    }
    resp_public_lapsi = client_tester2.post("/api/v1/lapset/", data_lapsi)
    assert_status_code(resp_public_lapsi, 201)

    public_lapsi_url = json.loads(resp_public_lapsi.content)["url"]

    data_vakapaatos = {
        "lapsi": public_lapsi_url,
        "tuntimaara_viikossa": 45,
        "jarjestamismuoto_koodi": "jm03",
        "vuorohoito_kytkin": True,
        "tilapainen_vaka_kytkin": False,
        "vuorohoito": True,
        "alkamis_pvm": "2021-01-05",
        "hakemus_pvm": "2021-01-01",
        "lahdejarjestelma": "1",
    }

    resp_vakapaatos = client_tester2.post("/api/v1/varhaiskasvatuspaatokset/", data_vakapaatos)
    assert_status_code(resp_vakapaatos, 201)

    vakapaatos_url = json.loads(resp_vakapaatos.content)["url"]

    return vakapaatos_url


def _load_base_data_for_kela_error_testing():
    client_tester2 = SetUpTestClient("tester2").client()  # tallentaja, huoltaja tallentaja vakajarjestaja 1
    client_tester5 = SetUpTestClient("tester5").client()  # tallentaja, vakajarjestaja 2

    henkilo = Henkilo.objects.get(henkilo_oid="1.2.246.562.24.7777777777766")
    data_henkilo = {
        "henkilotunnus": decrypt_henkilotunnus(henkilo.henkilotunnus),
        "etunimet": "Minna Maija",
        "kutsumanimi": "Maija",
        "sukunimi": "Suroinen",
    }
    resp_henkilo = client_tester2.post("/api/v1/henkilot/", data_henkilo)
    assert_status_code(resp_henkilo, 200)

    resp_henkilo = client_tester5.post("/api/v1/henkilot/", data_henkilo)
    assert_status_code(resp_henkilo, 200)

    henkilo_url = json.loads(resp_henkilo.content)["url"]

    # public daycare child
    data_public_lapsi = {"henkilo": henkilo_url, "vakatoimija": "/api/v1/vakajarjestajat/1/", "lahdejarjestelma": "1"}
    resp_public_lapsi = client_tester2.post("/api/v1/lapset/", data_public_lapsi)
    assert_status_code(resp_public_lapsi, 201)

    public_lapsi_url = json.loads(resp_public_lapsi.content)["url"]

    data_private_lapsi = {"henkilo": henkilo_url, "vakatoimija": "/api/v1/vakajarjestajat/2/", "lahdejarjestelma": "1"}

    resp_private_lapsi = client_tester5.post("/api/v1/lapset/", data_private_lapsi)
    assert_status_code(resp_private_lapsi, 201)

    private_lapsi_url = json.loads(resp_private_lapsi.content)["url"]

    data_private_vakapaatos = {
        "lapsi": private_lapsi_url,
        "tuntimaara_viikossa": 45,
        "jarjestamismuoto_koodi": "jm04",
        "vuorohoito_kytkin": True,
        "tilapainen_vaka_kytkin": False,
        "vuorohoito": True,
        "alkamis_pvm": "2021-01-05",
        "hakemus_pvm": "2021-01-01",
        "lahdejarjestelma": "1",
    }

    data_public_vakapaatos = {
        "lapsi": public_lapsi_url,
        "tuntimaara_viikossa": 45,
        "jarjestamismuoto_koodi": "jm01",
        "vuorohoito_kytkin": True,
        "tilapainen_vaka_kytkin": True,
        "vuorohoito": True,
        "alkamis_pvm": "2021-01-05",
        "hakemus_pvm": "2021-01-01",
        "lahdejarjestelma": "1",
    }

    resp_public_vakapaatos = client_tester2.post("/api/v1/varhaiskasvatuspaatokset/", data_public_vakapaatos)
    assert_status_code(resp_public_vakapaatos, 201)

    resp_private_vakapaatos = client_tester5.post("/api/v1/varhaiskasvatuspaatokset/", data_private_vakapaatos)
    assert_status_code(resp_public_vakapaatos, 201)

    public_vakapaatos_url = json.loads(resp_public_vakapaatos.content)["url"]
    private_vakapaatos_url = json.loads(resp_private_vakapaatos.content)["url"]

    return public_vakapaatos_url, private_vakapaatos_url


def _get_iso_datetime_now():
    return timezone.now().isoformat().replace("+", "%2B")


def _validate_historical_basic_single_result(self, resp, instance_id, action):
    assert_status_code(resp, status.HTTP_200_OK)
    results = json.loads(resp.content)["results"]
    self.assertEqual(len(results), 1)
    single_result = results[0]
    self.assertEqual(single_result["id"], instance_id)
    self.assertEqual(single_result["action"], action)
    return single_result


def _test_simple_historical_api(
    self,
    username,
    headers,
    model,
    historical_api_path,
    api_path,
    create_dict,
    patch_dict,
    use_api_to_create=False,
    use_api_to_delete=False,
):
    client = SetUpTestClient(username).client()
    mock_admin_user("tester2")
    client_admin = SetUpTestClient("tester2").client()

    object_count = model.objects.all().count()

    base_url = f"/api/reporting/v1/{historical_api_path}/"
    resp = client.get(base_url, **headers)
    assert_status_code(resp, status.HTTP_200_OK)
    self.assertEqual(len(json.loads(resp.content)["results"]), object_count)

    datetime_gt = _get_iso_datetime_now()
    # Wait for 0.1 seconds so database action happens after datetime_gt
    time.sleep(0.1)
    if use_api_to_create and api_path:
        resp = client_admin.post(api_path, json.dumps(create_dict), content_type="application/json")
        assert_status_code(resp, status.HTTP_201_CREATED)
        object_instance = model.objects.get(id=json.loads(resp.content)["id"])
    else:
        object_instance = model.objects.create(**create_dict)
    object_id = object_instance.id
    datetime_lte = _get_iso_datetime_now()

    resp = client.get(f"{base_url}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte}", **headers)
    _validate_historical_basic_single_result(self, resp, object_id, ChangeType.CREATED.value)

    datetime_gt_2 = _get_iso_datetime_now()
    # Wait for 0.1 seconds so database action happens after datetime_gt
    time.sleep(0.1)
    if api_path:
        assert_status_code(client_admin.patch(f"{api_path}{object_id}/", patch_dict), status.HTTP_200_OK)
    else:
        for key, value in patch_dict.items():
            setattr(object_instance, key, value)
        object_instance.save()
    datetime_lte_2 = _get_iso_datetime_now()

    resp = client.get(f"{base_url}?datetime_gt={datetime_gt_2}&datetime_lte={datetime_lte_2}", **headers)
    _validate_historical_basic_single_result(self, resp, object_id, ChangeType.MODIFIED.value)
    for key, value in patch_dict.items():
        self.assertEqual(json.loads(resp.content)["results"][0][key], value)

    resp = client.get(f"{base_url}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_2}", **headers)
    _validate_historical_basic_single_result(self, resp, object_id, ChangeType.CREATED.value)

    datetime_gt_3 = _get_iso_datetime_now()
    # Wait for 0.1 seconds so database action happens after datetime_gt
    time.sleep(0.1)
    if use_api_to_delete and api_path:
        assert_status_code(client_admin.delete(f"{api_path}{object_id}/", patch_dict), status.HTTP_204_NO_CONTENT)
    else:
        object_instance.delete()
    datetime_lte_3 = _get_iso_datetime_now()

    resp = client.get(f"{base_url}?datetime_gt={datetime_gt_3}&datetime_lte={datetime_lte_3}", **headers)
    _validate_historical_basic_single_result(self, resp, object_id, ChangeType.DELETED.value)

    resp = client.get(f"{base_url}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_2}", **headers)
    _validate_historical_basic_single_result(self, resp, object_id, ChangeType.CREATED.value)

    resp = client.get(f"{base_url}?datetime_gt={datetime_gt}&datetime_lte={datetime_lte_3}", **headers)
    assert_status_code(resp, status.HTTP_200_OK)
    self.assertEqual(len(json.loads(resp.content)["results"]), 0)

    resp_no_permissions = SetUpTestClient("kela_luovutuspalvelu").client().get(base_url, **kela_headers)
    assert_status_code(resp_no_permissions, status.HTTP_403_FORBIDDEN)
    assert_validation_error(resp_no_permissions, "errors", "PE006", "User does not have permission to perform this action.")
