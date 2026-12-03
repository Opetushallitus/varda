import datetime
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from copy import copy
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from botocore.exceptions import ClientError
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from varda.clients.aws_s3_client import Client as S3Client
from varda.constants import TYOSUHDE_KOODI_MAARAAIKAINEN, YRITYSMUOTO_KUNTA
from varda.enums.koodistot import Koodistot
from varda.enums.reporting import ReportStatus
from varda.enums.supported_language import SupportedLanguage
from varda.enums.translation import Translation as T
from varda.excel_export import create_mass_excel_report_task
from varda.excel_export.base import BaseExcelReportGenerator
from varda.excel_export.constants import ExcelReportSubtype, ExcelReportType
from varda.excel_export.reports import REPORT_GENERATORS, vuosiraportti as vuosiraportti_module
from varda.excel_export.reports.maksutieto_puuttuu import (
    MaksutietoPuuttuuLapsiReportGenerator,
    create_maksutieto_puuttuu_lapsi_json_from_data,
    load_maksutieto_puuttuu_lapsi_data,
)
from varda.excel_export.reports.puutteelliset import (
    PuutteellisetLapsiReportGenerator,
    _format_error_dates,
    create_puutteelliset_json_from_data,
    load_puutteelliset_data,
)
from varda.excel_export.reports.toimipaikat import (
    ToimipaikatVoimassaReportGenerator,
    create_toimipaikat_voimassa_json_from_data,
    load_toimipaikat_voimassa_data,
)
from varda.excel_export.reports.tyontekijatiedot import (
    TyontekijatiedotMaaraaikaisetVoimassaReportGenerator,
    TyontekijatiedotVoimassaReportGenerator,
    _massahaku_snapshot,
    create_tyontekijatiedot_json_from_data,
    create_tyontekijatiedot_voimassa_json_from_data,
    load_tyontekijatiedot_data,
)
from varda.excel_export.reports.vakatiedot import (
    MAKSUTIETO_HEADERS,
    VAKASUHDE_HEADERS,
    VakatiedotVoimassaReportGenerator,
    create_vakatiedot_json_from_data,
    load_vakatiedot_data,
)
from varda.excel_export.reports.vuosiraportti import (
    VuosiraporttiReportGenerator,
    create_vuosiraportti_json_from_data,
    load_vuosiraportti_data,
)
from varda.excel_export.storage import (
    _delete_maksutieto_puuttuu_local_artifacts,
    _delete_maksutieto_puuttuu_s3_artifacts,
    _delete_puutteelliset_s3_artifacts,
    _delete_toimipaikat_s3_artifacts,
    _delete_tyontekijatiedot_s3_artifacts,
    _delete_vakatiedot_s3_artifacts,
    delete_excel_reports_earlier_than,
    get_excel_local_file_path,
    get_maksutieto_puuttuu_json_nimet,
    get_puutteelliset_json_nimet,
    get_toimipaikat_json_nimet,
    get_tyontekijatiedot_json_nimet,
    get_vakatiedot_json_nimet,
    read_maksutieto_puuttuu_json,
    read_maksutieto_puuttuu_json_access,
    read_toimipaikat_json,
    read_tyontekijatiedot_json,
    read_tyontekijatiedot_json_access,
    read_vakatiedot_json,
    read_vakatiedot_json_access,
    read_vuosiraportti_json,
    store_maksutieto_puuttuu_json,
    store_toimipaikat_json,
    store_tyontekijatiedot_json,
)
from varda.excel_export.workbook import AutofitWorkbook
from varda.misc import encrypt_string, hash_string
from varda.misc_queries import get_yearly_report_lapsi_ids, get_yearly_report_vaka_data
from varda.models import (
    Henkilo,
    Huoltaja,
    Huoltajuussuhde,
    KieliPainotus,
    Lapsi,
    Maksutieto,
    Organisaatio,
    Palvelussuhde,
    PaosToiminta,
    ToiminnallinenPainotus,
    Toimipaikka,
    Tukipaatos,
    Tutkinto,
    Tyontekija,
    Tyoskentelypaikka,
    Varhaiskasvatuspaatos,
    Varhaiskasvatussuhde,
    Z2_CodeTranslation,
    Z3_AdditionalCasUserFields,
    Z8_ExcelReport,
    Z12_DataAccessLog,
)

REPORT_TYPE = "TEST_REPORT_TYPE"


def _read_xlsx_rows(path):
    namespace = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as workbook:
        shared_strings = []
        if "xl/sharedStrings.xml" in workbook.namelist():
            shared_xml = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(text.text or "" for text in item.findall(".//main:t", namespace))
                for item in shared_xml.findall("main:si", namespace)
            ]
        workbook_xml = ET.fromstring(workbook.read("xl/workbook.xml"))
        sheet_names = [sheet.attrib["name"] for sheet in workbook_xml.findall(".//main:sheet", namespace)]
        sheets = {}
        for sheet_number, sheet_name in enumerate(sheet_names, start=1):
            sheet_xml = ET.fromstring(workbook.read(f"xl/worksheets/sheet{sheet_number}.xml"))
            rows = []
            for row in sheet_xml.findall(".//main:row", namespace):
                values = {}
                for cell in row.findall("main:c", namespace):
                    column = 0
                    for character in cell.attrib["r"]:
                        if character.isalpha():
                            column = column * 26 + ord(character.upper()) - ord("A") + 1
                    value = cell.find("main:v", namespace)
                    if value is None:
                        values[column] = None
                    elif cell.attrib.get("t") == "s":
                        values[column] = shared_strings[int(value.text)]
                    else:
                        values[column] = float(value.text) if "." in value.text else int(value.text)
                rows.append([values.get(column) for column in range(1, max(values, default=0) + 1)])
            sheets[sheet_name] = rows
    return sheet_names, sheets


def _excel_date_serial(value):
    if value is None:
        return None
    date_value = datetime.date.fromisoformat(value)
    return (date_value - datetime.date(1899, 12, 30)).days


class PuutteellisetJsonShapeTests(SimpleTestCase):
    def test_format_error_dates_returns_none_without_both_date_attributes(self):
        self.assertIsNone(_format_error_dates(SimpleNamespace(alkamis_pvm=datetime.date.today())))
        self.assertIsNone(_format_error_dates(SimpleNamespace(paattymis_pvm=datetime.date.today())))

    def test_each_puutteelliset_report_preserves_exact_entities_and_multiple_puutteet(self):
        deficiencies = [
            {
                "error_code": "TA006",
                "description": "paattymis_pvm must be before or equal to Toimipaikka paattymis_pvm.",
                "model_name": "Tyoskentelypaikka",
                "model_id": 12,
                "voimassaolo": "01.01.2020-31.12.2025",
            },
            {
                "error_code": "TA013",
                "description": "paattymis_pvm must be before or equal to Toimipaikka paattymis_pvm.",
                "model_name": "Tyoskentelypaikka",
                "model_id": 13,
                "voimassaolo": None,
            },
        ]
        cases = (
            (
                ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
                "puutteelliset_toimipaikat",
                {
                    "toimipaikka_id": 5,
                    "nimi": "Toimipaikka",
                    "organisaatio_oid": "1.2.3",
                    "lahdejarjestelma": None,
                    "puutteet": deficiencies,
                },
                {
                    "toimipaikka_id": 5,
                    "nimi": "Toimipaikka",
                    "oid": "1.2.3",
                    "lahdejarjestelma": None,
                    "puutteet": deficiencies,
                },
            ),
            (
                ExcelReportType.PUUTTEELLISET_LAPSI.value,
                "puutteelliset_lapset",
                {
                    "lapsi_id": 7,
                    "henkilo_id": 8,
                    "henkilo_oid": "1.2.8",
                    "etunimet": None,
                    "sukunimi": "Lapsi",
                    "hetu": None,
                    "turvakielto": False,
                    "paos_kytkin": False,
                    "oma_organisaatio_id": 1,
                    "oma_organisaatio_oid": "1.2.1",
                    "oma_organisaatio_nimi": "Org",
                    "paos_organisaatio_id": None,
                    "paos_organisaatio_oid": None,
                    "paos_organisaatio_nimi": None,
                    "lahdejarjestelma": None,
                    "puutteet": deficiencies,
                },
                {
                    "lapsi_id": 7,
                    "henkilo_id": 8,
                    "henkilo_oid": "1.2.8",
                    "etunimet": None,
                    "sukunimi": "Lapsi",
                    "hetu": None,
                    "turvakielto": False,
                    "paos_kytkin": False,
                    "oma_organisaatio_id": 1,
                    "oma_organisaatio_oid": "1.2.1",
                    "oma_organisaatio_nimi": "Org",
                    "paos_organisaatio_id": None,
                    "paos_organisaatio_oid": None,
                    "paos_organisaatio_nimi": None,
                    "lahdejarjestelma": None,
                    "puutteet": deficiencies,
                },
            ),
            (
                ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
                "puutteelliset_tyontekijat",
                {
                    "tyontekija_id": 9,
                    "henkilo_id": 10,
                    "henkilo_oid": "1.2.10",
                    "etunimet": "Työntekijä",
                    "sukunimi": None,
                    "hetu": None,
                    "turvakielto": False,
                    "lahdejarjestelma": None,
                    "puutteet": deficiencies,
                },
                {
                    "tyontekija_id": 9,
                    "henkilo_id": 10,
                    "henkilo_oid": "1.2.10",
                    "etunimet": "Työntekijä",
                    "sukunimi": None,
                    "hetu": None,
                    "turvakielto": False,
                    "lahdejarjestelma": None,
                    "puutteet": deficiencies,
                },
            ),
        )
        for report_type, key, entry, expected_entry in cases:
            with self.subTest(report_type=report_type):
                result = create_puutteelliset_json_from_data({"entries": [entry]}, report_type)
                self.assertEqual(result, {"raportti": report_type, "schema_version": 1, key: [expected_entry]})
                self.assertNotIn("id", result[key][0])


class _PuutteellisetMassahakuMixin:
    fixtures = ["fixture_basics"]

    def setUp(self):
        self.today = datetime.date.today()
        self.organization = Organisaatio.objects.create(
            nimi="Puuteorganisaatio",
            y_tunnus="1234567-9",
            organisaatio_oid="1.2.246.562.10.99999999990",
            kunta_koodi="091",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
            organisaatiotyyppi=["VAKAJARJESTAJA"],
        )
        self.toimipaikka = Toimipaikka.objects.create(
            vakajarjestaja=self.organization,
            nimi="Puute toimipaikka",
            organisaatio_oid="1.2.246.562.10.99999999991",
            kayntiosoite="Testikatu 1",
            kayntiosoite_postinumero="00100",
            kayntiosoite_postitoimipaikka="Helsinki",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            kunta_koodi="091",
            toimintakieli_koodi=["fi"],
            jarjestamismuoto_koodi=["1"],
            varhaiskasvatuspaikat=0,
            alkamis_pvm=self.today - datetime.timedelta(days=30),
            lahdejarjestelma="1",
        )
        self.child_henkilo = self._create_henkilo("Lapsi")
        self.lapsi = Lapsi.objects.create(henkilo=self.child_henkilo, vakatoimija=self.organization)
        paatos = Varhaiskasvatuspaatos.objects.create(
            lapsi=self.lapsi,
            tuntimaara_viikossa=20,
            jarjestamismuoto_koodi="jm02",
            hakemus_pvm=self.today - datetime.timedelta(days=30),
            alkamis_pvm=self.today - datetime.timedelta(days=20),
            paattymis_pvm=self.today - datetime.timedelta(days=1),
            lahdejarjestelma="1",
        )
        self.suhde = Varhaiskasvatussuhde.objects.create(
            toimipaikka=self.toimipaikka,
            varhaiskasvatuspaatos=paatos,
            alkamis_pvm=self.today - datetime.timedelta(days=20),
            lahdejarjestelma="1",
        )
        self.employee_henkilo = self._create_henkilo("Työntekijä")
        self.tyontekija = Tyontekija.objects.create(
            henkilo=self.employee_henkilo, vakajarjestaja=self.organization, lahdejarjestelma="1"
        )
        Tutkinto.objects.create(henkilo=self.employee_henkilo, vakajarjestaja=self.organization, tutkinto_koodi="003")
        self.service_user = User.objects.create_user(username="puutteelliset-service")
        Z3_AdditionalCasUserFields.objects.create(user=self.service_user, kayttajatyyppi="PALVELU")
        Group.objects.create(name=f"VARDA_RAPORTTIEN_KATSELIJA_{self.organization.organisaatio_oid}").user_set.add(
            self.service_user
        )
        self.admin_user = User.objects.create_user(username="puutteelliset-admin", is_staff=True)
        for permission in ("VARDA-KATSELIJA", "HUOLTAJATIETO_KATSELU", "HENKILOSTO_TYONTEKIJA_KATSELIJA"):
            Group.objects.create(name=f"{permission}_{self.organization.organisaatio_oid}").user_set.add(self.admin_user)

    def _create_henkilo(self, name):
        oid = 10000000000 + Henkilo.objects.count()
        return Henkilo.objects.create(
            henkilotunnus="",
            henkilotunnus_unique_hash="",
            henkilo_oid=f"1.2.246.562.24.{oid}",
            etunimet=name,
            kutsumanimi=name,
            sukunimi="Testi",
        )

    def _create_puutteellinen_toimipaikka(self, index):
        toimipaikka = Toimipaikka.objects.create(
            vakajarjestaja=self.organization,
            nimi=f"Puute toimipaikka {index}",
            organisaatio_oid=f"1.2.246.562.10.99999999{index:02d}",
            kayntiosoite="Testikatu 1",
            kayntiosoite_postinumero="00100",
            kayntiosoite_postitoimipaikka="Helsinki",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            kunta_koodi="091",
            toimintakieli_koodi=["fi"],
            jarjestamismuoto_koodi=["1"],
            varhaiskasvatuspaikat=0,
            alkamis_pvm=self.today - datetime.timedelta(days=30),
            lahdejarjestelma="1",
        )
        child = Lapsi.objects.create(henkilo=self._create_henkilo(f"Lapsi {index}"), vakatoimija=self.organization)
        paatos = Varhaiskasvatuspaatos.objects.create(
            lapsi=child,
            tuntimaara_viikossa=20,
            jarjestamismuoto_koodi="jm02",
            hakemus_pvm=self.today - datetime.timedelta(days=30),
            alkamis_pvm=self.today - datetime.timedelta(days=20),
            lahdejarjestelma="1",
        )
        Varhaiskasvatussuhde.objects.create(
            toimipaikka=toimipaikka,
            varhaiskasvatuspaatos=paatos,
            alkamis_pvm=self.today - datetime.timedelta(days=20),
            lahdejarjestelma="1",
        )

    def _report(self, report_type, user=None, organization=None):
        return Z8_ExcelReport.objects.create(
            password=encrypt_string("test"),
            status=ReportStatus.FINISHED.value,
            report_type=report_type,
            target_date=self.today,
            language=SupportedLanguage.FI.value,
            organisaatio=organization or self.organization,
            user=user or self.service_user,
        )

    def _load(self, report_type):
        report = self._report(report_type)
        generator = REPORT_GENERATORS[report_type](report)
        return generator, load_puutteelliset_data(generator)

    def _assert_puutteet(self, data, key, entity_id, expected):
        self.assertEqual([entry[key] for entry in data["entries"]], [entity_id])
        self.assertEqual(
            [
                (p["error_code"], p["description"], p["model_name"], p["model_id"], p["voimassaolo"])
                for p in data["entries"][0]["puutteet"]
            ],
            expected,
        )


class PuutteellisetMassahakuDatabaseTests(_PuutteellisetMassahakuMixin, TestCase):
    def test_each_report_type_loads_exact_entities_and_puutteet(self):
        cases = (
            (
                ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
                "toimipaikka_id",
                self.toimipaikka.id,
                [
                    (
                        "TP020",
                        "varhaiskasvatuspaikat cannot be zero when Toimipaikka has related Varhaiskasvatussuhde objects that are active.",
                        "toimipaikka",
                        self.toimipaikka.id,
                        f"{(self.today - datetime.timedelta(days=30)).strftime('%d.%m.%Y')}-",
                    ),
                ],
            ),
            (
                ExcelReportType.PUUTTEELLISET_LAPSI.value,
                "lapsi_id",
                self.lapsi.id,
                [
                    (
                        "VS012",
                        "Varhaiskasvatussuhde must have paattymis_pvm because Varhaiskasvatuspaatos has paattymis_pvm.",
                        "varhaiskasvatussuhde",
                        self.suhde.id,
                        f"{(self.today - datetime.timedelta(days=20)).strftime('%d.%m.%Y')}-",
                    ),
                    ("HE018", "Henkilo is missing national identification number.", "lapsi", self.lapsi.id, None),
                ],
            ),
            (
                ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
                "tyontekija_id",
                self.tyontekija.id,
                [
                    ("PS008", "Tyontekija must have at least one Palvelussuhde.", "tyontekija", self.tyontekija.id, None),
                    ("HE018", "Henkilo is missing national identification number.", "tyontekija", self.tyontekija.id, None),
                ],
            ),
        )
        for report_type, key, entity_id, expected in cases:
            with self.subTest(report_type=report_type):
                generator, data = self._load(report_type)
                self._assert_puutteet(data, key, entity_id, expected)
                json_data = create_puutteelliset_json_from_data(data, report_type)
                json_key = {
                    "PUUTTEELLISET_TOIMIPAIKKA": "puutteelliset_toimipaikat",
                    "PUUTTEELLISET_LAPSI": "puutteelliset_lapset",
                    "PUUTTEELLISET_TYONTEKIJA": "puutteelliset_tyontekijat",
                }[report_type]
                self.assertEqual(json_data[json_key][0]["puutteet"], data["entries"][0]["puutteet"])

    def test_other_organization_has_an_exactly_empty_report(self):
        other = Organisaatio.objects.create(
            nimi="Toinen puuteorganisaatio",
            y_tunnus="1234567-8",
            organisaatio_oid="1.2.246.562.10.99999999992",
            kunta_koodi="091",
            postiosoite="Testikatu 2",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
            organisaatiotyyppi=["VAKAJARJESTAJA"],
        )
        for report_type in (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        ):
            with self.subTest(report_type=report_type):
                report = self._report(report_type, organization=other)
                data = load_puutteelliset_data(REPORT_GENERATORS[report_type](report))
                self.assertEqual(data["entries"], [])
                self.assertEqual(data["excel_rows"], [])

    def test_each_report_type_returns_two_exact_entities_without_duplication(self):
        second_toimipaikka = Toimipaikka.objects.create(
            vakajarjestaja=self.organization,
            nimi="Puute toinen toimipaikka",
            organisaatio_oid="1.2.246.562.10.99999999995",
            kayntiosoite="Testikatu 5",
            kayntiosoite_postinumero="00100",
            kayntiosoite_postitoimipaikka="Helsinki",
            postiosoite="Testikatu 5",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            kunta_koodi="091",
            toimintakieli_koodi=["fi"],
            jarjestamismuoto_koodi=["1"],
            varhaiskasvatuspaikat=0,
            alkamis_pvm=self.today - datetime.timedelta(days=2),
            lahdejarjestelma="1",
        )
        second_child = Lapsi.objects.create(henkilo=self._create_henkilo("Toinen lapsi"), vakatoimija=self.organization)
        second_decision = Varhaiskasvatuspaatos.objects.create(
            lapsi=second_child,
            tuntimaara_viikossa=20,
            jarjestamismuoto_koodi="jm02",
            hakemus_pvm=self.today - datetime.timedelta(days=2),
            alkamis_pvm=self.today - datetime.timedelta(days=1),
            paattymis_pvm=self.today - datetime.timedelta(days=1),
            lahdejarjestelma="1",
        )
        second_suhde = Varhaiskasvatussuhde.objects.create(
            toimipaikka=second_toimipaikka,
            varhaiskasvatuspaatos=second_decision,
            alkamis_pvm=self.today - datetime.timedelta(days=1),
            lahdejarjestelma="1",
        )
        second_employee = Tyontekija.objects.create(
            henkilo=self._create_henkilo("Toinen työntekijä"),
            vakajarjestaja=self.organization,
            lahdejarjestelma="1",
        )
        cases = (
            (
                ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
                "toimipaikka_id",
                [second_toimipaikka.id, self.toimipaikka.id],
                [
                    [
                        (
                            "TP020",
                            "varhaiskasvatuspaikat cannot be zero when Toimipaikka has related Varhaiskasvatussuhde objects that are active.",
                            "toimipaikka",
                            second_toimipaikka.id,
                            f"{(self.today - datetime.timedelta(days=2)).strftime('%d.%m.%Y')}-",
                        )
                    ],
                    [
                        (
                            "TP020",
                            "varhaiskasvatuspaikat cannot be zero when Toimipaikka has related Varhaiskasvatussuhde objects that are active.",
                            "toimipaikka",
                            self.toimipaikka.id,
                            f"{(self.today - datetime.timedelta(days=30)).strftime('%d.%m.%Y')}-",
                        )
                    ],
                ],
            ),
            (
                ExcelReportType.PUUTTEELLISET_LAPSI.value,
                "lapsi_id",
                [second_child.id, self.lapsi.id],
                [
                    [
                        (
                            "VS012",
                            "Varhaiskasvatussuhde must have paattymis_pvm because Varhaiskasvatuspaatos has paattymis_pvm.",
                            "varhaiskasvatussuhde",
                            second_suhde.id,
                            f"{(self.today - datetime.timedelta(days=1)).strftime('%d.%m.%Y')}-",
                        ),
                        ("HE018", "Henkilo is missing national identification number.", "lapsi", second_child.id, None),
                    ],
                    [
                        (
                            "VS012",
                            "Varhaiskasvatussuhde must have paattymis_pvm because Varhaiskasvatuspaatos has paattymis_pvm.",
                            "varhaiskasvatussuhde",
                            self.suhde.id,
                            f"{(self.today - datetime.timedelta(days=20)).strftime('%d.%m.%Y')}-",
                        ),
                        ("HE018", "Henkilo is missing national identification number.", "lapsi", self.lapsi.id, None),
                    ],
                ],
            ),
            (
                ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
                "tyontekija_id",
                [second_employee.id, self.tyontekija.id],
                [
                    [
                        ("TU004", "Tyontekija must have at least one Tutkinto.", "tyontekija", second_employee.id, None),
                        ("HE018", "Henkilo is missing national identification number.", "tyontekija", second_employee.id, None),
                    ],
                    [
                        ("PS008", "Tyontekija must have at least one Palvelussuhde.", "tyontekija", self.tyontekija.id, None),
                        ("HE018", "Henkilo is missing national identification number.", "tyontekija", self.tyontekija.id, None),
                    ],
                ],
            ),
        )
        for report_type, entity_key, expected_ids, expected_puutteet in cases:
            with self.subTest(report_type=report_type):
                _, data = self._load(report_type)
                self.assertEqual([entry[entity_key] for entry in data["entries"]], expected_ids)
                self.assertEqual(
                    [
                        [
                            (
                                puute["error_code"],
                                puute["description"],
                                puute["model_name"],
                                puute["model_id"],
                                puute["voimassaolo"],
                            )
                            for puute in entry["puutteet"]
                        ]
                        for entry in data["entries"]
                    ],
                    expected_puutteet,
                )
                json_key = {
                    ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value: "puutteelliset_toimipaikat",
                    ExcelReportType.PUUTTEELLISET_LAPSI.value: "puutteelliset_lapset",
                    ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value: "puutteelliset_tyontekijat",
                }[report_type]
                json_data = create_puutteelliset_json_from_data(data, report_type)
                self.assertEqual([entry[entity_key] for entry in json_data[json_key]], expected_ids)
                self.assertEqual(
                    [entry["puutteet"] for entry in json_data[json_key]],
                    [entry["puutteet"] for entry in data["entries"]],
                )

    def test_lapsi_query_count_does_not_scale_with_entity_count(self):
        report_type = ExcelReportType.PUUTTEELLISET_LAPSI.value
        Lapsi.objects.create(henkilo=self._create_henkilo("Toinen lapsi"), vakatoimija=self.organization)
        with CaptureQueriesContext(connections[settings.READER_DB]) as two_entity_queries:
            _, two_entity_data = self._load(report_type)
        self.assertGreater(len(two_entity_queries), 0)
        self.assertEqual(len(two_entity_data["entries"]), 2)
        for index in range(18):
            Lapsi.objects.create(
                henkilo=self._create_henkilo(f"Lapsi {index + 3}"),
                vakatoimija=self.organization,
            )
        with CaptureQueriesContext(connections[settings.READER_DB]) as twenty_entity_queries:
            _, twenty_entity_data = self._load(report_type)
        self.assertEqual(len(twenty_entity_data["entries"]), 20)
        self.assertLessEqual(len(twenty_entity_queries), len(two_entity_queries) + 1)

    def test_tyontekija_query_count_is_captured_on_reader_connection(self):
        report_type = ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value
        Tyontekija.objects.create(henkilo=self._create_henkilo("Toinen työntekijä"), vakajarjestaja=self.organization)
        with CaptureQueriesContext(connections[settings.READER_DB]) as two_entity_queries:
            _, two_entity_data = self._load(report_type)
        self.assertEqual(len(two_entity_data["entries"]), 2)
        for index in range(18):
            Tyontekija.objects.create(henkilo=self._create_henkilo(f"Työntekijä {index + 3}"), vakajarjestaja=self.organization)
        with CaptureQueriesContext(connections[settings.READER_DB]) as twenty_entity_queries:
            _, twenty_entity_data = self._load(report_type)
        self.assertGreater(len(twenty_entity_queries), 0)
        self.assertEqual(len(twenty_entity_data["entries"]), 20)
        self.assertLessEqual(len(twenty_entity_queries), len(two_entity_queries) + 1)

    def test_toimipaikka_query_count_is_captured_on_reader_connection(self):
        report_type = ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value
        self._create_puutteellinen_toimipaikka(2)
        with CaptureQueriesContext(connections[settings.READER_DB]) as two_entity_queries:
            _, two_entity_data = self._load(report_type)
        self.assertEqual(len(two_entity_data["entries"]), 2)
        for index in range(3, 21):
            self._create_puutteellinen_toimipaikka(index)
        with CaptureQueriesContext(connections[settings.READER_DB]) as twenty_entity_queries:
            _, twenty_entity_data = self._load(report_type)
        self.assertGreater(len(twenty_entity_queries), 0)
        self.assertEqual(len(twenty_entity_data["entries"]), 20)
        self.assertLessEqual(len(twenty_entity_queries), len(two_entity_queries) + 1)

    def test_paos_perspectives_use_the_correct_organization_names(self):
        paos_organization = Organisaatio.objects.create(
            nimi="PAOS toimija",
            y_tunnus="1234567-7",
            organisaatio_oid="1.2.246.562.10.99999999993",
            kunta_koodi="091",
            postiosoite="Testikatu 3",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
            organisaatiotyyppi=["VAKAJARJESTAJA"],
        )
        oma_organization = Organisaatio.objects.create(
            nimi="OMA toimija",
            y_tunnus="1234567-6",
            organisaatio_oid="1.2.246.562.10.99999999994",
            kunta_koodi="091",
            postiosoite="Testikatu 4",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
            organisaatiotyyppi=["VAKAJARJESTAJA"],
        )
        paos_at_report_org = Lapsi.objects.create(
            henkilo=self._create_henkilo("PAOS A"),
            oma_organisaatio=oma_organization,
            paos_organisaatio=self.organization,
            paos_kytkin=True,
        )
        oma_at_report_org = Lapsi.objects.create(
            henkilo=self._create_henkilo("PAOS B"),
            oma_organisaatio=self.organization,
            paos_organisaatio=paos_organization,
            paos_kytkin=True,
        )
        report = self._report(ExcelReportType.PUUTTEELLISET_LAPSI.value)
        generator = PuutteellisetLapsiReportGenerator(report)
        data = load_puutteelliset_data(generator)
        entries = {entry["lapsi_id"]: entry for entry in data["entries"]}
        self.assertEqual(set(entries), {self.lapsi.id, paos_at_report_org.id, oma_at_report_org.id})
        for lapsi_id, expected_organization in (
            (paos_at_report_org.id, oma_organization),
            (oma_at_report_org.id, paos_organization),
        ):
            without_entity = generator._get_instance_values(entries[lapsi_id])
            entity = Lapsi.objects.select_related("henkilo", "paos_organisaatio", "oma_organisaatio").get(id=lapsi_id)
            with_entity = generator._get_instance_values(entries[lapsi_id], entity=entity)
            expected_values = (
                without_entity[:7]
                + [
                    expected_organization.nimi,
                    expected_organization.organisaatio_oid,
                ]
                + without_entity[9:]
            )
            self.assertEqual(without_entity, expected_values)
            self.assertEqual(with_entity, expected_values)

    def test_original_and_materialized_excel_cells_match_for_all_types(self):
        class Worksheet:
            def __init__(self):
                self.cells = {}

            def write(self, row, column, value, *args):
                self.cells[(row, column)] = value

            def write_datetime(self, row, column, value, *args):
                self.cells[(row, column)] = value

        class Workbook:
            def __init__(self):
                self.worksheet = Worksheet()

            def add_worksheet(self, name):
                return self.worksheet

        for report_type in (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        ):
            report = self._report(report_type)
            materialized_generator = REPORT_GENERATORS[report_type](report)
            data = load_puutteelliset_data(materialized_generator)
            materialized_generator.report_data = data
            materialized_generator.workbook = Workbook()
            materialized_generator._create_excel_report()
            original_generator = REPORT_GENERATORS[report_type](self._report(report_type, user=self.admin_user))
            original_generator.workbook = Workbook()
            original_generator._create_excel_report()
            self.assertEqual(
                materialized_generator.workbook.worksheet.cells,
                original_generator.workbook.worksheet.cells,
                report_type,
            )


class _TestReportGenerator(BaseExcelReportGenerator):
    filename_key = T.EXCEL_FILENAME_VAKATIEDOT_VOIMASSA

    def _create_excel_report(self):
        pass


class ExcelReportGeneratorDatabaseAliasTests(SimpleTestCase):
    @staticmethod
    def _report():
        return SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=None,
            toimipaikka=None,
        )

    def test_excel_report_generator_uses_default_database_alias(self):
        report = self._report()

        generator = _TestReportGenerator(report)

        self.assertEqual(generator.data_db_alias, DEFAULT_DB_ALIAS)

    def test_excel_report_generator_uses_explicit_database_alias(self):
        report = self._report()

        generator = _TestReportGenerator(report, data_db_alias="reader")

        self.assertEqual(generator.data_db_alias, "reader")

    def test_vuosiraportti_materialized_code_cache_is_read_after_assignment(self):
        report = self._report()
        report.report_subtype = ExcelReportSubtype.HENKILOSTO.value
        generator = VuosiraporttiReportGenerator(report)
        generator.report_data = {
            "koodistot": {"tehtavanimike": [{"code_value": "TN01", "name": "Teacher"}]},
            "koodisto_codes": {"tehtavanimike": ["tn01"]},
        }

        with mock.patch.object(BaseExcelReportGenerator, "_get_koodisto_with_translations", side_effect=AssertionError):
            self.assertEqual(generator._codes("tehtavanimike"), ["tn01"])
            self.assertEqual(
                generator._get_koodisto_with_translations("tehtavanimike"),
                [{"code_value": "TN01", "name": "Teacher"}],
            )

    def test_vuosiraportti_ui_aggregate_queries_reader_database(self):
        report = self._report()
        report.report_subtype = ExcelReportSubtype.VARHAISKASVATUS.value
        generator = VuosiraporttiReportGenerator(report)
        with mock.patch(
            "varda.excel_export.reports.vuosiraportti.get_yearly_report_toimipaikka_data",
            return_value={"value": 1},
        ) as query:
            self.assertEqual(generator._aggregate("data", query, "poiminta", "tilasto", 1), {"value": 1})
            query.assert_called_once_with("poiminta", "tilasto", 1, data_db_alias=settings.READER_DB)

    def test_vuosiraportti_json_normalizes_decimal_aggregate_values(self):
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            toimipaikka=None,
            report_subtype=ExcelReportSubtype.HENKILOSTO.value,
            target_date=datetime.date(2026, 12, 31),
            target_date_secondary=datetime.date(2026, 12, 31),
        )
        report_data = {
            "organisaatio": {"oid": "1.2.3", "nimi": "Test", "yritysmuoto": "", "aktiivinen": True},
            "koodistot": {},
            "tyoskentelypaikka_data": {},
            "multiple_tehtavanimike_count": 0,
            "palvelussuhde_data": {},
            "vuokrattu_henkilosto_data": [1, Decimal("12.34")],
            "fixed_term_data": {},
        }

        json_data = create_vuosiraportti_json_from_data(report_data, report)

        self.assertEqual(json_data["sections"]["henkilosto"]["vuokrattu_henkilosto_data"], [1, 12.34])

    def test_vuosiraportti_json_uses_semantic_aggregate_grouping_keys(self):
        report = SimpleNamespace(
            report_subtype=ExcelReportSubtype.VARHAISKASVATUS.value,
            target_date=datetime.date(2026, 12, 31),
            target_date_secondary=datetime.date(2026, 12, 31),
        )
        totals = {"lapsi_count": 1}
        report_data = {
            "organisaatio": {},
            "koodistot": {},
            "vaka_data": {None: {None: totals}, False: {"tm01": {"lapsi_count": 2}}, True: {}},
            "maksutieto_data": {None: {None: {"count": 3}, "mp01": {"count": 2}}, False: {}, True: {}},
            "toimipaikka_data": {},
            "toiminnallinen_painotus_count": 0,
            "kielipainotus_data": {},
            "toimintakieli_data": [],
            "support": {},
        }

        json_data = create_vuosiraportti_json_from_data(report_data, report)
        vaka_data = json_data["sections"]["varhaiskasvatus"]["vaka_data"]
        maksutieto_data = json_data["sections"]["varhaiskasvatus"]["maksutieto_data"]

        self.assertEqual(vaka_data["all"]["all_toimintamuodot"]["lapsi_count"], 1)
        self.assertEqual(vaka_data["non_paos"]["tm01"]["lapsi_count"], 2)
        self.assertEqual(maksutieto_data["all"]["all_maksun_perusteet"]["count"], 3)
        self.assertEqual(maksutieto_data["all"]["mp01"]["count"], 2)
        self.assertNotIn("None", vaka_data)
        self.assertNotIn("False", vaka_data)
        self.assertNotIn("True", vaka_data)
        self.assertEqual(json_data["schema_version"], 1)

    def test_vuosiraportti_json_uses_semantic_henkilosto_grouping_keys(self):
        report = SimpleNamespace(
            report_subtype=ExcelReportSubtype.HENKILOSTO.value,
            target_date=datetime.date(2026, 12, 31),
            target_date_secondary=datetime.date(2026, 12, 31),
        )
        report_data = {
            "organisaatio": {},
            "koodistot": {},
            "tyoskentelypaikka_data": {
                None: {"henkilo_count": 3},
                "84724": {"henkilo_count": 1},
            },
            "multiple_tehtavanimike_count": 1,
            "palvelussuhde_data": {
                None: {None: {"palvelussuhde_count": 4}, "1": {"palvelussuhde_count": 2}},
                "2": {None: {"palvelussuhde_count": 1}},
            },
            "vuokrattu_henkilosto_data": [],
            "fixed_term_data": [],
        }

        henkilosto = create_vuosiraportti_json_from_data(report_data, report)["sections"]["henkilosto"]

        self.assertEqual(henkilosto["tyoskentelypaikka_data"]["all_tehtavanimikkeet"]["henkilo_count"], 3)
        self.assertEqual(henkilosto["tyoskentelypaikka_data"]["84724"]["henkilo_count"], 1)
        self.assertEqual(henkilosto["palvelussuhde_data"]["all_tyosuhteet"]["all_tyoajat"]["palvelussuhde_count"], 4)
        self.assertEqual(henkilosto["palvelussuhde_data"]["all_tyosuhteet"]["1"]["palvelussuhde_count"], 2)
        self.assertEqual(henkilosto["palvelussuhde_data"]["2"]["all_tyoajat"]["palvelussuhde_count"], 1)
        self.assertNotIn("None", henkilosto["tyoskentelypaikka_data"])
        self.assertNotIn("None", henkilosto["palvelussuhde_data"])
        self.assertNotIn("None", henkilosto["palvelussuhde_data"]["all_tyosuhteet"])

    def test_vuosiraportti_loader_skips_organization_count_and_support_for_employee_subtype(self):
        organization = SimpleNamespace(
            id=1,
            organisaatio_oid="1.2.3",
            nimi="Test",
            yritysmuoto="",
            alkamis_pvm=datetime.date(2020, 1, 1),
            paattymis_pvm=None,
        )
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            toimipaikka=None,
            report_subtype=ExcelReportSubtype.HENKILOSTO.value,
            target_date=datetime.date(2026, 12, 31),
            target_date_secondary=datetime.date(2026, 12, 31),
            organisaatio=organization,
            _state=SimpleNamespace(fields_cache={}),
        )
        generator = VuosiraporttiReportGenerator(report, data_db_alias="reader")
        with (
            mock.patch.object(vuosiraportti_module.Organisaatio.objects, "using") as using,
            mock.patch.object(generator, "_get_koodisto_with_translations", return_value=[]),
            mock.patch.object(vuosiraportti_module, "get_koodisto_codes_lower", return_value=[]),
            mock.patch.object(
                vuosiraportti_module,
                "get_yearly_report_tyontekija_ids",
                return_value={
                    "palvelussuhde_id_array": [],
                    "tyoskentelypaikka_id_array": [],
                },
            ),
            mock.patch.object(vuosiraportti_module, "get_yearly_report_tyoskentelypaikka_data", return_value={}),
            mock.patch.object(vuosiraportti_module, "get_yearly_report_tyontekija_multiple_tehtavanimike_count", return_value=0),
            mock.patch.object(vuosiraportti_module, "get_yearly_report_palvelussuhde_data", return_value={}),
            mock.patch.object(vuosiraportti_module, "get_yearly_report_vuokrattu_henkilosto_data", return_value=(0, 0)),
            mock.patch.object(vuosiraportti_module, "get_yearly_report_fixed_term_data", return_value=[]),
            mock.patch.object(vuosiraportti_module, "get_yearly_report_organisaatio_count") as organization_count,
            mock.patch.object(vuosiraportti_module, "get_latest_tilastointi_pvm_before_date") as support_date,
            mock.patch.object(vuosiraportti_module, "get_tuen_tiedot_tuen_taso_paatosmaaras") as support_data,
            mock.patch("varda.excel_export.base.get_translation", side_effect=lambda key, language: key),
        ):
            using.return_value.get.return_value = organization
            data = load_vuosiraportti_data(generator)

        organization_count.assert_not_called()
        support_date.assert_not_called()
        support_data.assert_not_called()
        self.assertNotIn("toimipaikka_data", data)

    def test_tyontekijatiedot_excel_renderer_uses_materialized_data(self):
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=None,
            toimipaikka=None,
        )
        report_data = {
            "tyontekijat": [],
            "koodistot": {koodisto.value: [] for koodisto in Koodistot},
            "henkilo_id_oid_set": set(),
        }
        generator = TyontekijatiedotVoimassaReportGenerator(report, report_data=report_data)
        with (
            mock.patch.object(generator, "_get_tyontekijatiedot_queryset", side_effect=AssertionError),
            mock.patch.object(generator, "_add_worksheet") as add_worksheet,
            mock.patch.object(generator, "_write_headers"),
        ):
            generator._create_excel_report()

        add_worksheet.assert_called_once()

    def test_tyontekijatiedot_json_uses_requested_report_type(self):
        report_data = {"tyontekijat": [], "koodistot": {koodisto.value: [] for koodisto in Koodistot}}

        json_data = create_tyontekijatiedot_json_from_data(
            report_data, ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value
        )

        self.assertEqual(json_data["raportti"], ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value)
        self.assertEqual(json_data["schema_version"], 1)
        self.assertEqual(json_data["tyontekijat"], [])

    def test_vakatiedot_json_preserves_excel_fields_and_native_types(self):
        report_data = {
            "varhaiskasvatustiedot": [
                {
                    "excel_values": ["1.2.3", "Ada", "Lovelace"],
                    "henkilo": {
                        "oppijanumero": "1.2.3",
                        "etunimet": "Ada",
                        "sukunimi": "Lovelace",
                        "hetu": None,
                        "turvakielto": True,
                        "lapsi_id": 4,
                        "paos_kytkin": True,
                        "paos_organisaatio": {"nimi": "PAOS", "oid": "1.2.9"},
                    },
                    "varhaiskasvatuspaatos": {
                        "id": 5,
                        "hakemus_pvm": "2026-01-01",
                        "alkamis_pvm": "2026-02-01",
                        "paattymis_pvm": None,
                        "jarjestamismuoto": "jm01",
                        "jarjestamismuoto_nimi": "Päiväkoti",
                        "paivittainen_vaka_kytkin": True,
                        "kokopaivainen_vaka_kytkin": False,
                        "vuorohoito_kytkin": True,
                        "tuntimaara_viikossa": 30.0,
                        "tilapainen_vaka_kytkin": False,
                    },
                    "varhaiskasvatussuhde": {
                        "id": 6,
                        "alkamis_pvm": "2026-02-01",
                        "paattymis_pvm": None,
                        "toimipaikka": {"nimi": "Paikka", "oid": "1.2.8", "id": 7},
                    },
                }
            ],
            "maksutiedot": [
                {
                    "excel_values": ["1.2.3", "Ada", "Lovelace"],
                    "lapsi": {
                        "oppijanumero": "1.2.3",
                        "etunimet": "Ada",
                        "sukunimi": "Lovelace",
                        "hetu": None,
                        "turvakielto": True,
                        "lapsi_id": 4,
                        "paos_kytkin": True,
                        "paos_organisaatio": {"nimi": "PAOS", "oid": "1.2.9"},
                    },
                    "maksutieto": {
                        "id": 8,
                        "alkamis_pvm": "2026-02-01",
                        "paattymis_pvm": None,
                        "perheen_koko": 3,
                        "maksun_peruste": "mp01",
                        "maksun_peruste_nimi": "Tulot",
                        "asiakasmaksu": 100.0,
                        "palveluseteli_arvo": 50.0,
                    },
                    "huoltaja": {
                        "oppijanumero": "1.2.4",
                        "etunimet": "Grace",
                        "sukunimi": "Hopper",
                    },
                }
            ],
        }

        json_data = create_vakatiedot_json_from_data(report_data)

        paatos = json_data["varhaiskasvatustiedot"][0]["varhaiskasvatuspaatos"]
        self.assertTrue(paatos["paivittainen_vaka_kytkin"])
        self.assertFalse(paatos["kokopaivainen_vaka_kytkin"])
        self.assertTrue(paatos["vuorohoito_kytkin"])
        self.assertEqual(paatos["tuntimaara_viikossa"], 30.0)
        self.assertFalse(paatos["tilapainen_vaka_kytkin"])
        payment_child = json_data["maksutiedot"][0]["lapsi"]
        self.assertTrue(payment_child["turvakielto"])
        self.assertTrue(payment_child["paos_kytkin"])
        self.assertEqual(payment_child["paos_organisaatio"]["oid"], "1.2.9")

    def test_vakatiedot_admin_json_is_restricted_to_admin_excel_columns(self):
        report_data = {
            "varhaiskasvatustiedot": [
                {"excel_values": ["1.2.3", "010101-123A"], "henkilo": {"oppijanumero": "1.2.3", "hetu": "010101-123A"}}
            ],
            "maksutiedot": [],
        }

        json_data = create_vakatiedot_json_from_data(report_data)

        self.assertEqual(json_data["varhaiskasvatustiedot"][0], {"henkilo": report_data["varhaiskasvatustiedot"][0]["henkilo"]})

    def test_toimipaikat_json_nests_painotukset_without_duplicate_toimipaikat(self):
        report_data = {
            "koodistot": {
                name: []
                for name in (
                    "kunta",
                    "kasvatusopillinen_jarjestelma",
                    "toiminnallinen_painotus",
                    "kieli",
                    "kielipainotustyyppi",
                    "toimintamuoto",
                    "jarjestamismuoto",
                    "lahdejarjestelma",
                )
            },
            "toimipaikat": [
                {
                    "nimi": "Toimipaikka",
                    "oid": "1.2.3",
                    "id": 1,
                    "lahdejarjestelma": None,
                    "tunniste": None,
                    "palveluntuottaja": None,
                    "alkamis_pvm": datetime.date(2026, 1, 1),
                    "paattymis_pvm": None,
                    "kasvatusopillinen_jarjestelma": None,
                    "toimintamuoto": None,
                    "toimintakieli": [],
                    "jarjestamismuoto": [],
                    "varhaiskasvatuspaikat": 10,
                    "kunta": None,
                    "kayntiosoite": "Katu 1",
                    "kayntiosoite_postinumero": "00100",
                    "kayntiosoite_postitoimipaikka": "Helsinki",
                    "postiosoite": "Katu 1",
                    "postinumero": "00100",
                    "postitoimipaikka": "Helsinki",
                    "puhelinnumero": "010",
                    "sahkopostiosoite": "test@example.com",
                    "painotukset": [
                        {
                            "id": 2,
                            "lahdejarjestelma": None,
                            "tunniste": None,
                            "toiminnallinen_painotus": "1",
                            "kielipainotus": None,
                            "kielipainotuksen_tyyppi": None,
                            "alkamis_pvm": datetime.date(2026, 1, 1),
                            "paattymis_pvm": None,
                        }
                    ],
                }
            ],
        }

        json_data = create_toimipaikat_voimassa_json_from_data(report_data)

        self.assertEqual(len(json_data["toimipaikat"]), 1)
        self.assertEqual(len(json_data["toimipaikat"][0]["painotukset"]), 1)
        self.assertEqual(json_data["toimipaikat"][0]["painotukset"][0]["id"], 2)

    def test_maksutieto_puuttuu_excel_streams_without_materializing(self):
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=None,
            toimipaikka=None,
            target_date=datetime.date(2026, 1, 1),
        )
        lapsi = {
            "vakatoimija__nimi": "Järjestäjä",
            "henkilo__henkilo_oid": "1.2.3",
            "henkilo__etunimet": "Etunimi",
            "henkilo__sukunimi": "Sukunimi",
            "henkilo__henkilotunnus": None,
            "henkilo__id": 1,
            "id": 2,
            "active_huoltajuussuhteet_count": 1,
        }
        generator = MaksutietoPuuttuuLapsiReportGenerator(report)
        with (
            mock.patch.object(generator, "_get_lapset_queryset", return_value=mock.Mock(iterator=lambda **kwargs: iter([lapsi]))),
            mock.patch(
                "varda.excel_export.reports.maksutieto_puuttuu.load_maksutieto_puuttuu_lapsi_data",
                side_effect=AssertionError,
            ),
            mock.patch.object(generator, "_add_worksheet"),
            mock.patch.object(generator, "_write_headers"),
            mock.patch.object(generator, "_write_row") as write_row,
        ):
            generator._create_excel_report()

        self.assertEqual(write_row.call_args.args[1], 1)
        self.assertEqual(write_row.call_args.args[2], ["Järjestäjä", "1.2.3", "Etunimi", "Sukunimi", None, 2, 1])

    def test_maksutieto_puuttuu_materialized_json_has_one_child_and_access_data(self):
        report_data = {
            "lapset": [
                {
                    "vakatoimija_nimi": "Järjestäjä",
                    "oppijanumero": "1.2.3",
                    "etunimet": "Etunimi",
                    "sukunimi": "Sukunimi",
                    "hetu": None,
                    "lapsi_id": 2,
                    "voimassa_olevien_huoltajuussuhteiden_maara": 0,
                }
            ],
            "henkilo_id_oid_set": {(1, "1.2.3")},
        }
        json_data = create_maksutieto_puuttuu_lapsi_json_from_data(report_data)
        self.assertEqual(json_data["raportti"], ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value)
        self.assertEqual(len(json_data["lapset"]), 1)
        self.assertIsNone(json_data["lapset"][0]["hetu"])

        report = SimpleNamespace(id=123, report_type=ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value)
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(EXCEL_PATH=f"{temp_dir}/", PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, ENVIRONMENT_TYPE=None),
        ):
            store_maksutieto_puuttuu_json(report, json_data, report_data["henkilo_id_oid_set"])
            self.assertTrue(os.path.exists(get_maksutieto_puuttuu_json_nimet(report)["local"]))
            self.assertEqual(read_maksutieto_puuttuu_json(report), json_data)
            self.assertEqual(read_maksutieto_puuttuu_json_access(report), [(1, "1.2.3")])


class _MaksutietoPuuttuuLapsiFixtureMixin:
    def setUp(self):
        super().setUp()
        self.organisaatio = self._create_organization("1.2.246.562.10.99999999980", "1234567-0", "Järjestäjä A")
        self.other_organisaatio = self._create_organization("1.2.246.562.10.99999999981", "1234567-1", "Järjestäjä B")
        self.toimipaikka = self._create_toimipaikka(self.organisaatio, "1.2.246.562.10.99999999982")
        self.other_toimipaikka = self._create_toimipaikka(self.other_organisaatio, "1.2.246.562.10.99999999983")
        self.target_date = datetime.date(2026, 1, 1)
        self._oid = 10000000000

    def _create_organization(self, oid, y_tunnus, name):
        return Organisaatio.objects.create(
            nimi=name,
            y_tunnus=y_tunnus,
            organisaatio_oid=oid,
            kunta_koodi="091",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
        )

    def _create_toimipaikka(self, organisaatio, oid):
        return Toimipaikka.objects.create(
            vakajarjestaja=organisaatio,
            nimi=f"{organisaatio.nimi} toimipaikka",
            organisaatio_oid=oid,
            kayntiosoite="Testikatu 1",
            kayntiosoite_postinumero="00100",
            kayntiosoite_postitoimipaikka="Helsinki",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            kunta_koodi="091",
            puhelinnumero="091234567",
            sahkopostiosoite="test@example.com",
            kasvatusopillinen_jarjestelma_koodi="1",
            toimintamuoto_koodi="1",
            toimintakieli_koodi=["fi"],
            jarjestamismuoto_koodi=["1"],
            varhaiskasvatuspaikat=10,
            alkamis_pvm=datetime.date(2020, 1, 1),
            lahdejarjestelma="1",
        )

    def _create_child(self, name, vakatoimija=None, hetu=None):
        self._oid += 1
        henkilo = Henkilo.objects.create(
            henkilotunnus=encrypt_string(hetu) if hetu else "",
            henkilotunnus_unique_hash=hash_string(hetu) if hetu else "",
            henkilo_oid=f"1.2.246.562.24.{self._oid}",
            etunimet=name,
            kutsumanimi=name,
            sukunimi="Testi",
        )
        return Lapsi.objects.create(henkilo=henkilo, vakatoimija=vakatoimija)

    def _add_vaka(
        self,
        lapsi,
        paatos_start,
        paatos_end=None,
        suhde_start=None,
        suhde_end=None,
        toimipaikka=None,
    ):
        paatos = Varhaiskasvatuspaatos.objects.create(
            lapsi=lapsi,
            tuntimaara_viikossa=20,
            jarjestamismuoto_koodi="jm02",
            hakemus_pvm=paatos_start,
            alkamis_pvm=paatos_start,
            paattymis_pvm=paatos_end,
            lahdejarjestelma="1",
        )
        Varhaiskasvatussuhde.objects.create(
            toimipaikka=toimipaikka or self.toimipaikka,
            varhaiskasvatuspaatos=paatos,
            alkamis_pvm=suhde_start or paatos_start,
            paattymis_pvm=suhde_end,
            lahdejarjestelma="1",
        )

    def _add_huoltajuussuhde(self, lapsi, voimassa=True, maksutieto=None):
        self._oid += 1
        henkilo = Henkilo.objects.create(
            henkilo_oid=f"1.2.246.562.24.{self._oid}",
            etunimet="Huoltaja",
            kutsumanimi="Huoltaja",
            sukunimi="Testi",
        )
        huoltaja = Huoltaja.objects.create(henkilo=henkilo)
        huoltajuussuhde = Huoltajuussuhde.objects.create(
            lapsi=lapsi,
            huoltaja=huoltaja,
            voimassa_kytkin=voimassa,
        )
        if maksutieto:
            maksutieto.huoltajuussuhteet.add(huoltajuussuhde)
        return huoltajuussuhde

    def _add_maksutieto(self, lapsi, start, end=None):
        maksutieto = Maksutieto.objects.create(
            maksun_peruste_koodi="1",
            asiakasmaksu=100,
            alkamis_pvm=start,
            paattymis_pvm=end,
            lahdejarjestelma="1",
        )
        self._add_huoltajuussuhde(lapsi, maksutieto=maksutieto)

    def _report(self, organisaatio=None):
        return SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=organisaatio,
            toimipaikka=None,
            target_date=self.target_date,
        )


class MaksutietoPuuttuuLapsiDatabaseTests(_MaksutietoPuuttuuLapsiFixtureMixin, TestCase):
    def test_load_uses_real_relationships_and_original_date_semantics(self):
        included = self._create_child("Included", self.organisaatio, "010120A905T")
        self._add_vaka(included, datetime.date(2025, 1, 1), suhde_start=datetime.date(2025, 1, 1))
        self._add_huoltajuussuhde(included, voimassa=True)
        self._add_huoltajuussuhde(included, voimassa=False)

        decision_relationship_end_target = self._create_child("Decision relationship end target", self.organisaatio)
        self._add_vaka(
            decision_relationship_end_target,
            datetime.date(2025, 1, 1),
            paatos_end=self.target_date,
            suhde_start=datetime.date(2025, 1, 1),
            suhde_end=self.target_date,
        )

        active_payment_end_target = self._create_child("Active payment end target", self.organisaatio)
        self._add_vaka(active_payment_end_target, datetime.date(2025, 1, 1), suhde_start=datetime.date(2025, 1, 1))
        self._add_maksutieto(active_payment_end_target, datetime.date(2025, 1, 1), self.target_date)

        decision_relationship_start_target = self._create_child("Decision relationship start target", self.organisaatio)
        self._add_vaka(
            decision_relationship_start_target,
            self.target_date,
            suhde_start=self.target_date,
        )

        expired_payment = self._create_child("Expired payment", self.organisaatio)
        self._add_vaka(expired_payment, datetime.date(2025, 1, 1), suhde_start=datetime.date(2025, 1, 1))
        self._add_maksutieto(expired_payment, datetime.date(2025, 1, 1), datetime.date(2025, 12, 31))

        expired_vaka = self._create_child("Expired vaka", self.organisaatio)
        self._add_vaka(
            expired_vaka,
            datetime.date(2024, 1, 1),
            paatos_end=datetime.date(2025, 12, 31),
            suhde_start=datetime.date(2024, 1, 1),
            suhde_end=datetime.date(2025, 12, 31),
        )

        active_decision_expired_relation = self._create_child("Active decision expired relation", self.organisaatio)
        self._add_vaka(
            active_decision_expired_relation,
            datetime.date(2025, 1, 1),
            suhde_start=datetime.date(2025, 1, 1),
            suhde_end=datetime.date(2025, 12, 31),
        )

        expired_decision_active_relation = self._create_child("Expired decision active relation", self.organisaatio)
        self._add_vaka(
            expired_decision_active_relation,
            datetime.date(2024, 1, 1),
            paatos_end=datetime.date(2025, 12, 31),
            suhde_start=datetime.date(2025, 1, 1),
        )

        missing_custody = self._create_child("Missing custody", self.organisaatio)
        self._add_vaka(missing_custody, datetime.date(2025, 1, 1), suhde_start=datetime.date(2025, 1, 1))

        other_child = self._create_child("Other organization", self.other_organisaatio)
        other_vaka = Varhaiskasvatuspaatos.objects.create(
            lapsi=other_child,
            tuntimaara_viikossa=20,
            jarjestamismuoto_koodi="jm02",
            hakemus_pvm=datetime.date(2025, 1, 1),
            alkamis_pvm=datetime.date(2025, 1, 1),
            lahdejarjestelma="1",
        )
        Varhaiskasvatussuhde.objects.create(
            toimipaikka=self.other_toimipaikka,
            varhaiskasvatuspaatos=other_vaka,
            alkamis_pvm=datetime.date(2025, 1, 1),
            lahdejarjestelma="1",
        )

        paos_child = self._create_child("PAOS", vakatoimija=None)
        paos_child.oma_organisaatio = self.organisaatio
        paos_child.paos_organisaatio = self.other_organisaatio
        paos_child.paos_kytkin = True
        paos_child.save(update_fields=["oma_organisaatio", "paos_organisaatio", "paos_kytkin"])
        self._add_vaka(
            paos_child,
            datetime.date(2025, 1, 1),
            suhde_start=datetime.date(2025, 1, 1),
            toimipaikka=self.other_toimipaikka,
        )

        report_data = load_maksutieto_puuttuu_lapsi_data(MaksutietoPuuttuuLapsiReportGenerator(self._report(self.organisaatio)))

        report_children = {lapsi["etunimet"]: lapsi for lapsi in report_data["lapset"]}
        expected_lapsi_ids = {
            included.id,
            decision_relationship_end_target.id,
            decision_relationship_start_target.id,
            expired_payment.id,
            missing_custody.id,
        }
        self.assertEqual(
            {lapsi["lapsi_id"] for lapsi in report_data["lapset"]},
            expected_lapsi_ids,
        )
        self.assertNotIn("Active payment end target", report_children)
        self.assertNotIn("Expired vaka", report_children)
        self.assertNotIn("Active decision expired relation", report_children)
        self.assertNotIn("Expired decision active relation", report_children)
        self.assertNotIn("Other organization", report_children)
        self.assertNotIn("PAOS", report_children)
        self.assertEqual(report_children["Included"]["hetu"], "010120A905T")
        self.assertEqual(report_children["Included"]["voimassa_olevien_huoltajuussuhteiden_maara"], 1)
        self.assertEqual(report_children["Missing custody"]["voimassa_olevien_huoltajuussuhteiden_maara"], 0)
        self.assertEqual(len(report_data["lapset"]), len({lapsi["lapsi_id"] for lapsi in report_data["lapset"]}))
        self.assertEqual(
            set(report_data["henkilo_id_oid_set"]),
            {
                (child.henkilo_id, child.henkilo.henkilo_oid)
                for child in (
                    included,
                    decision_relationship_end_target,
                    decision_relationship_start_target,
                    expired_payment,
                    missing_custody,
                )
            },
        )
        all_organizations_data = load_maksutieto_puuttuu_lapsi_data(MaksutietoPuuttuuLapsiReportGenerator(self._report()))
        all_names = {lapsi["etunimet"] for lapsi in all_organizations_data["lapset"]}
        all_ids = {lapsi["lapsi_id"] for lapsi in all_organizations_data["lapset"]}
        other_organization_data = load_maksutieto_puuttuu_lapsi_data(
            MaksutietoPuuttuuLapsiReportGenerator(self._report(self.other_organisaatio))
        )
        self.assertEqual(
            {lapsi["lapsi_id"] for lapsi in other_organization_data["lapset"]},
            {other_child.id},
        )
        self.assertTrue(
            {
                included.id,
                decision_relationship_end_target.id,
                decision_relationship_start_target.id,
                expired_payment.id,
                missing_custody.id,
                other_child.id,
                paos_child.id,
            }.issubset(all_ids)
        )
        self.assertIn("PAOS", all_names)
        self.assertIn("Other organization", all_names)

    def test_streaming_and_materialized_excel_have_identical_cells(self):
        included = self._create_child("Included", self.organisaatio, "020120A905E")
        self._add_vaka(included, datetime.date(2025, 1, 1), suhde_start=datetime.date(2025, 1, 1))
        self._add_huoltajuussuhde(included)
        no_hetu = self._create_child("No HETU", self.organisaatio)
        self._add_vaka(no_hetu, datetime.date(2025, 1, 1), suhde_start=datetime.date(2025, 1, 1))
        self._add_huoltajuussuhde(no_hetu)
        self._add_huoltajuussuhde(no_hetu)
        report = self._report(self.organisaatio)
        report_data = load_maksutieto_puuttuu_lapsi_data(MaksutietoPuuttuuLapsiReportGenerator(report))

        def workbook_values(path):
            namespace = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            with zipfile.ZipFile(path) as workbook:
                shared_strings = []
                if "xl/sharedStrings.xml" in workbook.namelist():
                    shared_root = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
                    for item in shared_root.findall("main:si", namespace):
                        shared_strings.append("".join(item.itertext()))

                worksheets = {}
                worksheet_names = sorted(
                    name for name in workbook.namelist() if name.startswith("xl/worksheets/") and name.endswith(".xml")
                )
                for worksheet_name in worksheet_names:
                    root = ET.fromstring(workbook.read(worksheet_name))
                    cells = []
                    for cell in root.findall(".//main:c", namespace):
                        value = cell.find("main:v", namespace)
                        if value is None:
                            inline = cell.find("main:is", namespace)
                            resolved = "".join(inline.itertext()) if inline is not None else None
                        elif cell.get("t") == "s":
                            resolved = shared_strings[int(value.text)]
                        else:
                            resolved = value.text
                        cells.append((cell.get("r"), resolved))
                    worksheets[worksheet_name] = cells
                return worksheets

        def generate(materialized):
            with tempfile.TemporaryDirectory() as temp_dir:
                path = os.path.join(temp_dir, "report.xlsx")
                generator = MaksutietoPuuttuuLapsiReportGenerator(report, report_data=report_data if materialized else None)
                generator.workbook = AutofitWorkbook(path, {"default_date_format": "d.m.yyyy"})
                generator.integer_format = generator.workbook.add_format()
                generator.float_format = generator.workbook.add_format()
                generator.align_right_format = generator.workbook.add_format()
                with mock.patch.object(generator, "_get_translation", side_effect=lambda key: key.value):
                    generator._create_excel_report()
                generator.workbook.close()
                return workbook_values(path)

        self.assertEqual(generate(False), generate(True))
        json_data = create_maksutieto_puuttuu_lapsi_json_from_data(report_data)
        self.assertEqual(
            {lapsi["lapsi_id"] for lapsi in json_data["lapset"]},
            {lapsi["lapsi_id"] for lapsi in report_data["lapset"]},
        )
        self.assertEqual(len(json_data["lapset"]), len({lapsi["lapsi_id"] for lapsi in json_data["lapset"]}))
        json_by_id = {lapsi["lapsi_id"]: lapsi for lapsi in json_data["lapset"]}
        self.assertEqual(
            set(json_by_id),
            {included.id, no_hetu.id},
        )
        self.assertEqual(json_by_id[included.id]["hetu"], "020120A905E")
        self.assertIsNone(json_by_id[no_hetu.id]["hetu"])
        self.assertEqual(json_by_id[included.id]["voimassa_olevien_huoltajuussuhteiden_maara"], 1)
        self.assertEqual(json_by_id[no_hetu.id]["voimassa_olevien_huoltajuussuhteiden_maara"], 2)


class VakatiedotVoimassaDatabaseTests(_MaksutietoPuuttuuLapsiFixtureMixin, TestCase):
    def _create_henkilo(self, name):
        self._oid += 1
        return Henkilo.objects.create(
            henkilotunnus="",
            henkilotunnus_unique_hash="",
            henkilo_oid=f"1.2.246.562.24.{self._oid}",
            etunimet=name,
            kutsumanimi=name,
            sukunimi="Testi",
        )

    def _vakatiedot_report(self, organisaatio=None, toimipaikka=None):
        return SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=organisaatio or self.organisaatio,
            toimipaikka=toimipaikka,
            target_date=self.target_date,
            target_date_secondary=None,
        )

    def _load_vakatiedot(self, report):
        generator = VakatiedotVoimassaReportGenerator(report, data_db_alias=settings.READER_DB)
        with _massahaku_snapshot(settings.READER_DB):
            data = load_vakatiedot_data(generator)
        generator.report_data = data
        return generator, data

    def _create_active_child(self, name, toimipaikka=None, vakatoimija=None):
        child = self._create_child(name, vakatoimija or self.organisaatio)
        self._add_vaka(
            child,
            self.target_date - datetime.timedelta(days=30),
            suhde_start=self.target_date - datetime.timedelta(days=30),
            toimipaikka=toimipaikka or self.toimipaikka,
        )
        return child

    def _add_payment_with_guardians(self, child, guardian_count=2):
        self._add_maksutieto(child, self.target_date - datetime.timedelta(days=10))
        payment = Maksutieto.objects.order_by("-id").first()
        for index in range(guardian_count - 1):
            guardian_henkilo = self._create_henkilo(f"Guardian {index + 2}")
            guardian = Huoltaja.objects.create(henkilo=guardian_henkilo)
            relation = Huoltajuussuhde.objects.create(lapsi=child, huoltaja=guardian, voimassa_kytkin=True)
            payment.huoltajuussuhteet.add(relation)
        return payment

    def test_loader_uses_real_records_dates_multiplicity_and_guardian_access(self):
        child = self._create_active_child("Active")
        self._add_vaka(
            child,
            self.target_date - datetime.timedelta(days=10),
            suhde_start=self.target_date - datetime.timedelta(days=10),
        )
        self._add_maksutieto(child, self.target_date - datetime.timedelta(days=10))
        payment = Maksutieto.objects.order_by("-id").first()
        second_guardian_henkilo = self._create_henkilo("Second guardian")
        second_guardian = Huoltaja.objects.create(henkilo=second_guardian_henkilo)
        second_relation = Huoltajuussuhde.objects.create(lapsi=child, huoltaja=second_guardian, voimassa_kytkin=True)
        payment.huoltajuussuhteet.add(second_relation)

        expired = self._create_child("Expired", self.organisaatio)
        self._add_vaka(
            expired,
            self.target_date - datetime.timedelta(days=100),
            paatos_end=self.target_date - datetime.timedelta(days=2),
            suhde_start=self.target_date - datetime.timedelta(days=100),
            suhde_end=self.target_date - datetime.timedelta(days=2),
        )
        future = self._create_child("Future", self.organisaatio)
        self._add_vaka(
            future, self.target_date + datetime.timedelta(days=1), suhde_start=self.target_date + datetime.timedelta(days=1)
        )

        _, data = self._load_vakatiedot(self._vakatiedot_report())

        self.assertEqual(len(data["varhaiskasvatustiedot"]), 2)
        self.assertEqual(len(data["maksutiedot"]), 2)
        self.assertIn((child.henkilo_id, child.henkilo.henkilo_oid), data["henkilo_id_oid_set"])
        self.assertIn((second_guardian_henkilo.id, second_guardian_henkilo.henkilo_oid), data["henkilo_id_oid_set"])
        decision = data["varhaiskasvatustiedot"][0]["varhaiskasvatuspaatos"]
        self.assertIn("paivittainen_vaka_kytkin", decision)
        self.assertIn("tuntimaara_viikossa", decision)

    def test_paos_values_match_reporting_organization_perspective(self):
        paos_child = self._create_child("PAOS child", self.organisaatio)
        paos_child.oma_organisaatio = self.organisaatio
        paos_child.paos_organisaatio = self.other_organisaatio
        paos_child.paos_kytkin = True
        paos_child.save(update_fields=["oma_organisaatio", "paos_organisaatio", "paos_kytkin"])
        self._add_vaka(
            paos_child, self.target_date - datetime.timedelta(days=30), suhde_start=self.target_date - datetime.timedelta(days=30)
        )

        _, original_data = self._load_vakatiedot(self._vakatiedot_report(self.organisaatio))
        _, paos_data = self._load_vakatiedot(self._vakatiedot_report(self.other_organisaatio))

        original_paos = original_data["varhaiskasvatustiedot"][0]["henkilo"]["paos_organisaatio"]
        paos_paos = paos_data["varhaiskasvatustiedot"][0]["henkilo"]["paos_organisaatio"]
        self.assertEqual(original_paos["oid"], self.other_organisaatio.organisaatio_oid)
        self.assertEqual(paos_paos["oid"], self.organisaatio.organisaatio_oid)

    def test_materialized_report_has_both_worksheets_and_actual_rows_match_json(self):
        child = self._create_active_child("Workbook child")
        payment = self._add_payment_with_guardians(child, guardian_count=1)
        payment.perheen_koko = 3
        payment.maksun_peruste_koodi = "mp01"
        payment.save(update_fields=["perheen_koko", "maksun_peruste_koodi"])
        generator, data = self._load_vakatiedot(self._vakatiedot_report())
        json_data = create_vakatiedot_json_from_data(data)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "vakatiedot.xlsx")
            generator.workbook = AutofitWorkbook(path, {"default_date_format": "d.m.yyyy"})
            generator.integer_format = generator.workbook.add_format()
            generator.float_format = generator.workbook.add_format()
            generator.align_right_format = generator.workbook.add_format()
            with mock.patch.object(generator, "_get_translation", side_effect=lambda key: key.value):
                generator._create_excel_report()
            generator.workbook.close()
            sheet_names, sheets = _read_xlsx_rows(path)
            vaka_sheet = sheets[T.EXCEL_VARHAISKASVATUS.value]
            payment_sheet = sheets[T.EXCEL_MAKSUTIETO.value]
            vaka_headers = vaka_sheet[0]
            payment_headers = payment_sheet[0]
            vaka_row = vaka_sheet[1]
            payment_row = payment_sheet[1]

        vaka_json = json_data["varhaiskasvatustiedot"][0]
        child_json = vaka_json["henkilo"]
        decision_json = vaka_json["varhaiskasvatuspaatos"]
        relationship_json = vaka_json["varhaiskasvatussuhde"]
        payment_json = json_data["maksutiedot"][0]
        self.assertEqual(sheet_names, [T.EXCEL_VARHAISKASVATUS.value, T.EXCEL_MAKSUTIETO.value])
        self.assertEqual(vaka_headers, [header.value for header in VAKASUHDE_HEADERS])
        self.assertEqual(payment_headers, [header.value for header in MAKSUTIETO_HEADERS])
        self.assertEqual(len(vaka_sheet) - 1, len(json_data["varhaiskasvatustiedot"]))
        self.assertEqual(len(payment_sheet) - 1, len(json_data["maksutiedot"]))
        self.assertEqual(vaka_row[0], child_json["oppijanumero"])
        self.assertEqual(vaka_row[1], child_json["etunimet"])
        self.assertEqual(vaka_row[2], child_json["sukunimi"])
        self.assertEqual(vaka_row[3], child_json["hetu"])
        self.assertEqual(vaka_row[7], child_json["paos_organisaatio"]["nimi"] if child_json["paos_organisaatio"] else None)
        self.assertEqual(vaka_row[8], child_json["paos_organisaatio"]["oid"] if child_json["paos_organisaatio"] else None)
        self.assertEqual(vaka_row[10], decision_json["id"])
        self.assertEqual(vaka_row[11], _excel_date_serial(decision_json["hakemus_pvm"]))
        self.assertEqual(vaka_row[12], _excel_date_serial(decision_json["alkamis_pvm"]))
        self.assertIsNone(vaka_row[13])
        self.assertEqual(vaka_row[14], decision_json["jarjestamismuoto_nimi"])
        self.assertEqual(vaka_row[20], relationship_json["id"])
        self.assertEqual(vaka_row[21], _excel_date_serial(relationship_json["alkamis_pvm"]))
        self.assertIsNone(vaka_row[22])
        self.assertEqual(vaka_row[23], relationship_json["toimipaikka"]["nimi"])
        self.assertEqual(vaka_row[24], relationship_json["toimipaikka"]["oid"])
        self.assertEqual(vaka_row[25], relationship_json["toimipaikka"]["id"])
        self.assertEqual(payment_row[0], payment_json["lapsi"]["oppijanumero"])
        self.assertEqual(payment_row[1], payment_json["lapsi"]["etunimet"])
        self.assertEqual(payment_row[2], payment_json["lapsi"]["sukunimi"])
        self.assertEqual(payment_row[9], payment_json["maksutieto"]["id"])
        self.assertEqual(payment_row[10], _excel_date_serial(payment_json["maksutieto"]["alkamis_pvm"]))
        self.assertEqual(payment_row[12], payment_json["maksutieto"]["perheen_koko"])
        self.assertEqual(payment_row[13], payment_json["maksutieto"]["maksun_peruste_nimi"])
        self.assertEqual(payment_row[14], payment_json["maksutieto"]["asiakasmaksu"])
        self.assertEqual(payment_row[16], payment_json["huoltaja"]["oppijanumero"])
        self.assertEqual(payment_row[17], payment_json["huoltaja"]["etunimet"])
        self.assertEqual(payment_row[18], payment_json["huoltaja"]["sukunimi"])

    def test_ui_and_massahaku_vakatiedot_workbooks_match_for_paos_perspectives(self):
        child = self._create_active_child("Parity child")
        child.oma_organisaatio = self.organisaatio
        child.paos_organisaatio = self.other_organisaatio
        child.paos_kytkin = True
        child.save(update_fields=["oma_organisaatio", "paos_organisaatio", "paos_kytkin"])
        self._add_payment_with_guardians(child, guardian_count=1)

        with tempfile.TemporaryDirectory() as temp_dir:
            for index, organization in enumerate((self.organisaatio, self.other_organisaatio)):
                report = self._vakatiedot_report(organization)
                ui_generator = VakatiedotVoimassaReportGenerator(report)
                ui_path = os.path.join(temp_dir, f"ui-{index}.xlsx")
                ui_generator.workbook = AutofitWorkbook(ui_path, {"default_date_format": "d.m.yyyy"})
                ui_generator.integer_format = ui_generator.workbook.add_format()
                ui_generator.float_format = ui_generator.workbook.add_format()
                ui_generator.align_right_format = ui_generator.workbook.add_format()
                with mock.patch.object(ui_generator, "_get_translation", side_effect=lambda key: key.value):
                    ui_generator._create_excel_report()
                ui_generator.workbook.close()

                mass_generator = VakatiedotVoimassaReportGenerator(report, data_db_alias=settings.READER_DB)
                with mock.patch.object(mass_generator, "_get_translation", side_effect=lambda key: key.value):
                    with _massahaku_snapshot(settings.READER_DB):
                        report_data = load_vakatiedot_data(mass_generator)
                mass_generator.report_data = report_data
                mass_path = os.path.join(temp_dir, f"mass-{index}.xlsx")
                mass_generator.workbook = AutofitWorkbook(mass_path, {"default_date_format": "d.m.yyyy"})
                mass_generator.integer_format = mass_generator.workbook.add_format()
                mass_generator.float_format = mass_generator.workbook.add_format()
                mass_generator.align_right_format = mass_generator.workbook.add_format()
                with mock.patch.object(mass_generator, "_get_translation", side_effect=lambda key: key.value):
                    mass_generator._create_excel_report()
                mass_generator.workbook.close()

                self.assertEqual(_read_xlsx_rows(ui_path), _read_xlsx_rows(mass_path))
                self.assertEqual(len(report_data["varhaiskasvatustiedot"]), 1)
                self.assertEqual(len(report_data["maksutiedot"]), 1 if organization == self.organisaatio else 0)

    def test_ui_and_massahaku_vakatiedot_toimipaikka_payment_scope(self):
        child = self._create_active_child("Toimipaikka parity child")
        self._add_payment_with_guardians(child, guardian_count=1)
        report = self._vakatiedot_report(self.organisaatio, self.toimipaikka)

        with tempfile.TemporaryDirectory() as temp_dir:
            ui_generator = VakatiedotVoimassaReportGenerator(report)
            ui_path = os.path.join(temp_dir, "ui.xlsx")
            ui_generator.workbook = AutofitWorkbook(ui_path, {"default_date_format": "d.m.yyyy"})
            ui_generator.integer_format = ui_generator.workbook.add_format()
            ui_generator.float_format = ui_generator.workbook.add_format()
            ui_generator.align_right_format = ui_generator.workbook.add_format()
            with mock.patch.object(ui_generator, "_get_translation", side_effect=lambda key: key.value):
                ui_generator._create_excel_report()
            ui_generator.workbook.close()

            mass_generator = VakatiedotVoimassaReportGenerator(report, data_db_alias=settings.READER_DB)
            with mock.patch.object(mass_generator, "_get_translation", side_effect=lambda key: key.value):
                with _massahaku_snapshot(settings.READER_DB):
                    report_data = load_vakatiedot_data(mass_generator)
            mass_generator.report_data = report_data
            mass_path = os.path.join(temp_dir, "mass.xlsx")
            mass_generator.workbook = AutofitWorkbook(mass_path, {"default_date_format": "d.m.yyyy"})
            mass_generator.integer_format = mass_generator.workbook.add_format()
            mass_generator.float_format = mass_generator.workbook.add_format()
            mass_generator.align_right_format = mass_generator.workbook.add_format()
            with mock.patch.object(mass_generator, "_get_translation", side_effect=lambda key: key.value):
                mass_generator._create_excel_report()
            mass_generator.workbook.close()

            ui_sheet_names, ui_sheets = _read_xlsx_rows(ui_path)
            mass_sheet_names, mass_sheets = _read_xlsx_rows(mass_path)

        self.assertEqual(ui_sheet_names, mass_sheet_names)
        self.assertEqual(ui_sheet_names, [T.EXCEL_VARHAISKASVATUS.value])
        self.assertEqual(ui_sheets[T.EXCEL_VARHAISKASVATUS.value], mass_sheets[T.EXCEL_VARHAISKASVATUS.value])
        self.assertEqual(len(report_data["varhaiskasvatustiedot"]), 1)
        self.assertEqual(report_data["maksutiedot"], [])

    def test_toimipaikka_report_omits_payment_worksheet(self):
        child = self._create_active_child("Toimipaikka child")
        self._add_payment_with_guardians(child, guardian_count=1)
        _, organization_data = self._load_vakatiedot(self._vakatiedot_report(self.organisaatio))
        self.assertEqual(len(organization_data["maksutiedot"]), 1)
        generator, data = self._load_vakatiedot(self._vakatiedot_report(self.organisaatio, self.toimipaikka))

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "toimipaikka.xlsx")
            generator.workbook = AutofitWorkbook(path, {"default_date_format": "d.m.yyyy"})
            generator.integer_format = generator.workbook.add_format()
            generator.float_format = generator.workbook.add_format()
            generator.align_right_format = generator.workbook.add_format()
            with mock.patch.object(generator, "_get_translation", side_effect=lambda key: key.value):
                generator._create_excel_report()
            generator.workbook.close()
            sheet_names, _ = _read_xlsx_rows(path)

        self.assertEqual(sheet_names, [T.EXCEL_VARHAISKASVATUS.value])
        self.assertEqual(len(data["maksutiedot"]), 0)
        self.assertEqual(create_vakatiedot_json_from_data(data)["maksutiedot"], [])

    def test_loader_query_count_is_bounded_and_rendering_is_query_free(self):
        self._create_active_child("Small")
        self._add_payment_with_guardians(self._create_active_child("Small payment"))
        generator = VakatiedotVoimassaReportGenerator(self._vakatiedot_report(), data_db_alias=settings.READER_DB)
        with CaptureQueriesContext(connections[settings.READER_DB]) as small_queries:
            with _massahaku_snapshot(settings.READER_DB):
                load_vakatiedot_data(generator)
        for index in range(10):
            self._add_payment_with_guardians(self._create_active_child(f"Large {index}"))
        generator = VakatiedotVoimassaReportGenerator(self._vakatiedot_report(), data_db_alias=settings.READER_DB)
        with CaptureQueriesContext(connections[settings.READER_DB]) as large_queries:
            with _massahaku_snapshot(settings.READER_DB):
                large_data = load_vakatiedot_data(generator)
        self.assertGreater(len(small_queries), 0)
        self.assertGreater(len(large_queries), 0)
        self.assertLessEqual(len(large_queries), len(small_queries) + 1)

        generator.report_data = large_data
        with tempfile.TemporaryDirectory() as temp_dir:
            generator.workbook = AutofitWorkbook(os.path.join(temp_dir, "render.xlsx"), {"default_date_format": "d.m.yyyy"})
            generator.integer_format = generator.workbook.add_format()
            generator.float_format = generator.workbook.add_format()
            generator.align_right_format = generator.workbook.add_format()
            with CaptureQueriesContext(connections[settings.READER_DB]) as render_queries:
                with mock.patch.object(generator, "_get_translation", side_effect=lambda key: key.value):
                    generator._create_excel_report()
            generator.workbook.close()
        self.assertEqual(len(render_queries), 0)

    @override_settings(READER_DB=DEFAULT_DB_ALIAS, PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=False)
    def test_massahaku_task_generates_real_vakatiedot_artifacts_and_access_logs(self):
        user = User.objects.create_user(username="vakatiedot-massahaku")
        Group.objects.create(name=f"VARDA_RAPORTTIEN_KATSELIJA_{self.organisaatio.organisaatio_oid}").user_set.add(user)
        child = self._create_active_child("Task child")
        payment = self._add_payment_with_guardians(child, guardian_count=1)
        guardian_henkilo = payment.huoltajuussuhteet.first().huoltaja.henkilo
        report = Z8_ExcelReport.objects.create(
            user=user,
            organisaatio=self.organisaatio,
            report_type=ExcelReportType.VAKATIEDOT_VOIMASSA.value,
            target_date=self.target_date,
            language=SupportedLanguage.FI.value,
            password=encrypt_string("MassReportPass1"),
            status=ReportStatus.PENDING.value,
        )

        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            with (
                mock.patch("varda.excel_export.base._encrypt_excel_file", return_value=True),
                mock.patch("varda.excel_export.base.get_translation", side_effect=lambda key, language: key),
            ):
                create_mass_excel_report_task.run(report.id)

            report.refresh_from_db()
            self.assertEqual(report.status, ReportStatus.FINISHED.value)
            json_data = read_vakatiedot_json(report)
            access_data = read_vakatiedot_json_access(report)
            self.assertEqual(len(json_data["varhaiskasvatustiedot"]), 1)
            self.assertEqual(len(json_data["maksutiedot"]), 1)
            self.assertIn((child.henkilo_id, child.henkilo.henkilo_oid), access_data)
            self.assertIn((guardian_henkilo.id, guardian_henkilo.henkilo_oid), access_data)
            logged_access = set(Z12_DataAccessLog.objects.filter(user=user).values_list("henkilo_id", "henkilo_oid"))
            self.assertIn((child.henkilo_id, child.henkilo.henkilo_oid), logged_access)
            self.assertIn((guardian_henkilo.id, guardian_henkilo.henkilo_oid), logged_access)
            self.assertTrue(os.path.exists(get_vakatiedot_json_nimet(report)["local"]))
            self.assertTrue(os.path.exists(get_excel_local_file_path(report)))
            sheet_names, _ = _read_xlsx_rows(get_excel_local_file_path(report))
            self.assertEqual(len(sheet_names), 2)


class ToimipaikatJsonStorageTests(TestCase):
    def test_toimipaikat_json_artifacts_round_trip(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TOIMIPAIKAT_VOIMASSA.value)
        json_data = {"raportti": report.report_type, "schema_version": 1, "toimipaikat": []}

        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(EXCEL_PATH=f"{temp_dir}/", PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, ENVIRONMENT_TYPE=None),
        ):
            store_toimipaikat_json(report, json_data)

            self.assertTrue(os.path.exists(get_toimipaikat_json_nimet(report)["local"]))
            self.assertEqual(read_toimipaikat_json(report), json_data)


class MaksutietoPuuttuuJsonCleanupTests(SimpleTestCase):
    def test_local_cleanup_removes_json_and_access_sidecar(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value)
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(EXCEL_PATH=f"{temp_dir}/"),
        ):
            names = get_maksutieto_puuttuu_json_nimet(report)
            for path in (names["local"], names["access_local"]):
                with open(path, "wb") as artifact:
                    artifact.write(b"artifact")

            self.assertTrue(_delete_maksutieto_puuttuu_local_artifacts(report))
            self.assertFalse(os.path.exists(names["local"]))
            self.assertFalse(os.path.exists(names["access_local"]))

    def test_s3_cleanup_removes_json_and_access_sidecar(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value)
        names = get_maksutieto_puuttuu_json_nimet(report)
        s3_client = mock.Mock()
        s3_client.delete_file.return_value = True

        self.assertTrue(_delete_maksutieto_puuttuu_s3_artifacts(s3_client, report))
        self.assertEqual(
            s3_client.delete_file.call_args_list,
            [mock.call(names["object"]), mock.call(names["access_object"])],
        )


class ToimipaikatVoimassaDatabaseTests(TestCase):
    fixtures = ["fixture_basics"]

    def setUp(self):
        self.organisaatio = Organisaatio.objects.create(
            nimi="Massahaku järjestäjä",
            y_tunnus="1234567-9",
            organisaatio_oid="1.2.246.562.10.99999999990",
            kunta_koodi="091",
            postiosoite="Katu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
        )
        self.paos_organisaatio = Organisaatio.objects.create(
            nimi="PAOS tuottaja",
            y_tunnus="1234567-8",
            organisaatio_oid="1.2.246.562.10.99999999991",
            kunta_koodi="091",
            postiosoite="Katu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
        )

    def _create_toimipaikka(self, name, start_date, end_date=None, vakajarjestaja=None):
        return Toimipaikka.objects.create(
            vakajarjestaja=vakajarjestaja or self.organisaatio,
            nimi=name,
            organisaatio_oid=f"1.2.246.562.10.{abs(hash(name)) % 1000000000:09d}",
            kayntiosoite="Testikatu 1",
            kayntiosoite_postinumero="00100",
            kayntiosoite_postitoimipaikka="Helsinki",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            kunta_koodi="091",
            puhelinnumero="091234567",
            sahkopostiosoite="test@example.com",
            kasvatusopillinen_jarjestelma_koodi="1",
            toimintamuoto_koodi="1",
            toimintakieli_koodi=["fi"],
            jarjestamismuoto_koodi=["1"],
            varhaiskasvatuspaikat=10,
            alkamis_pvm=start_date,
            paattymis_pvm=end_date,
            lahdejarjestelma="20",
        )

    def _report(self, toimipaikka=None):
        return SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=self.organisaatio,
            toimipaikka=toimipaikka,
            target_date=datetime.date(2026, 8, 10),
            target_date_secondary=None,
        )

    def test_json_and_excel_share_three_painotus_rows_and_filter_scope(self):
        toimipaikka = self._create_toimipaikka("A Painotukset", datetime.date(2020, 1, 1))
        ToiminnallinenPainotus.objects.create(
            toimipaikka=toimipaikka,
            toimintapainotus_koodi="1",
            alkamis_pvm=datetime.date(2020, 1, 1),
            lahdejarjestelma="20",
        )
        ToiminnallinenPainotus.objects.create(
            toimipaikka=toimipaikka,
            toimintapainotus_koodi="2",
            alkamis_pvm=datetime.date(2020, 1, 1),
            lahdejarjestelma="20",
        )
        KieliPainotus.objects.create(
            toimipaikka=toimipaikka,
            kielipainotus_koodi="fi",
            kielipainotustyyppi_koodi="1",
            alkamis_pvm=datetime.date(2020, 1, 1),
            lahdejarjestelma="20",
        )
        self._create_toimipaikka("Expired", datetime.date(2020, 1, 1), datetime.date(2026, 8, 9))
        paos_toimipaikka = self._create_toimipaikka("Z PAOS", datetime.date(2020, 1, 1), vakajarjestaja=self.paos_organisaatio)
        PaosToiminta.objects.create(
            oma_organisaatio=self.organisaatio,
            paos_organisaatio=self.paos_organisaatio,
            paos_toimipaikka=paos_toimipaikka,
            voimassa_kytkin=True,
        )
        report = self._report()
        generator = ToimipaikatVoimassaReportGenerator(report)

        report_data = load_toimipaikat_voimassa_data(generator)
        json_data = create_toimipaikat_voimassa_json_from_data(report_data)

        self.assertEqual([item["nimi"] for item in json_data["toimipaikat"]], ["A Painotukset", "Z PAOS"])
        self.assertEqual(
            len(next(item for item in json_data["toimipaikat"] if item["nimi"] == "A Painotukset")["painotukset"]), 3
        )

        def capture_excel_rows(report_generator, report_data=None):
            rows = []
            report_generator.report_data = report_data
            report_generator._add_worksheet = mock.Mock()
            report_generator._write_headers = mock.Mock()
            report_generator._write_row = lambda sheet, index, values: rows.append(values)
            report_generator._create_excel_report()
            return rows

        actual_rows = capture_excel_rows(ToimipaikatVoimassaReportGenerator(report))
        materialized_rows = capture_excel_rows(ToimipaikatVoimassaReportGenerator(report), report_data)
        self.assertEqual(materialized_rows, actual_rows)
        self.assertEqual(len(materialized_rows), 4)
        self.assertEqual([row[0] for row in materialized_rows], ["A Painotukset", "A Painotukset", "A Painotukset", "Z PAOS"])
        painotus_ids = [painotus["id"] for painotus in report_data["toimipaikat"][0]["painotukset"]]
        self.assertEqual([row[23] for row in materialized_rows[:3]], painotus_ids)
        self.assertEqual(len(materialized_rows[3]), 23)

        filtered_generator = ToimipaikatVoimassaReportGenerator(self._report(toimipaikka=toimipaikka))
        filtered_data = load_toimipaikat_voimassa_data(filtered_generator)
        self.assertEqual([item["id"] for item in filtered_data["toimipaikat"]], [toimipaikka.id])

    def test_excel_keeps_one_row_for_toimipaikka_without_painotukset(self):
        toimipaikka = self._create_toimipaikka("No painotukset", datetime.date(2020, 1, 1))
        generator = ToimipaikatVoimassaReportGenerator(self._report())
        report_data = load_toimipaikat_voimassa_data(generator)
        rows = []
        generator.report_data = report_data
        generator._add_worksheet = mock.Mock()
        generator._write_headers = mock.Mock()
        generator._write_row = lambda sheet, index, values: rows.append(values)

        generator._create_excel_report()

        row = next(row for row in rows if row[0] == toimipaikka.nimi)
        self.assertEqual(len(rows), 1)
        self.assertEqual(row[0:3], [toimipaikka.nimi, toimipaikka.organisaatio_oid, toimipaikka.id])

    def test_expired_painotukset_are_preserved_in_excel_and_json(self):
        target_date = datetime.date(2026, 8, 10)
        toimipaikka = self._create_toimipaikka("Expired painotukset", datetime.date(2020, 1, 1))
        active_toiminnallinen = ToiminnallinenPainotus.objects.create(
            toimipaikka=toimipaikka,
            toimintapainotus_koodi="1",
            alkamis_pvm=datetime.date(2026, 1, 1),
            paattymis_pvm=datetime.date(2026, 12, 31),
            lahdejarjestelma="20",
        )
        expired_toiminnallinen = ToiminnallinenPainotus.objects.create(
            toimipaikka=toimipaikka,
            toimintapainotus_koodi="2",
            alkamis_pvm=datetime.date(2025, 1, 1),
            paattymis_pvm=datetime.date(2026, 8, 9),
            lahdejarjestelma="20",
        )
        active_kieli = KieliPainotus.objects.create(
            toimipaikka=toimipaikka,
            kielipainotus_koodi="fi",
            kielipainotustyyppi_koodi="1",
            alkamis_pvm=datetime.date(2026, 1, 1),
            paattymis_pvm=datetime.date(2026, 12, 31),
            lahdejarjestelma="20",
        )
        expired_kieli = KieliPainotus.objects.create(
            toimipaikka=toimipaikka,
            kielipainotus_koodi="sv",
            kielipainotustyyppi_koodi="1",
            alkamis_pvm=datetime.date(2025, 1, 1),
            paattymis_pvm=datetime.date(2026, 8, 9),
            lahdejarjestelma="20",
        )
        report = self._report()
        report.target_date = target_date

        def capture_rows(report_generator, report_data=None):
            rows = []
            report_generator.report_data = report_data
            report_generator._add_worksheet = mock.Mock()
            report_generator._write_headers = mock.Mock()
            report_generator._write_row = lambda sheet, index, values: rows.append(values)
            report_generator._create_excel_report()
            return rows

        original_rows = capture_rows(ToimipaikatVoimassaReportGenerator(report))
        report_data = load_toimipaikat_voimassa_data(ToimipaikatVoimassaReportGenerator(report))
        materialized_rows = capture_rows(ToimipaikatVoimassaReportGenerator(report), report_data)
        json_data = create_toimipaikat_voimassa_json_from_data(report_data)

        self.assertCountEqual(original_rows, materialized_rows)

        def excel_painotus(row):
            if row[26] is not None:
                return ("toiminnallinen", row[23], row[29], row[30])
            return ("kieli", row[23], row[29], row[30])

        expected_excel_painotukset = [
            ("toiminnallinen", active_toiminnallinen.id, active_toiminnallinen.alkamis_pvm, active_toiminnallinen.paattymis_pvm),
            (
                "toiminnallinen",
                expired_toiminnallinen.id,
                expired_toiminnallinen.alkamis_pvm,
                expired_toiminnallinen.paattymis_pvm,
            ),
            ("kieli", active_kieli.id, active_kieli.alkamis_pvm, active_kieli.paattymis_pvm),
            ("kieli", expired_kieli.id, expired_kieli.alkamis_pvm, expired_kieli.paattymis_pvm),
        ]
        self.assertCountEqual([excel_painotus(row) for row in original_rows], expected_excel_painotukset)
        self.assertCountEqual([excel_painotus(row) for row in materialized_rows], expected_excel_painotukset)

        self.assertEqual(len(json_data["toimipaikat"]), 1)
        self.assertEqual(len(json_data["toimipaikat"][0]["painotukset"]), 4)

        def json_painotus(painotus):
            painotus_type = "toiminnallinen" if painotus["toiminnallinen_painotus"] else "kieli"
            return (painotus_type, painotus["id"], painotus["alkamis_pvm"], painotus["paattymis_pvm"])

        expected_json_painotukset = [
            ("toiminnallinen", active_toiminnallinen.id, "2026-01-01", "2026-12-31"),
            ("toiminnallinen", expired_toiminnallinen.id, "2025-01-01", "2026-08-09"),
            ("kieli", active_kieli.id, "2026-01-01", "2026-12-31"),
            ("kieli", expired_kieli.id, "2025-01-01", "2026-08-09"),
        ]
        self.assertCountEqual(
            [json_painotus(painotus) for painotus in json_data["toimipaikat"][0]["painotukset"]],
            expected_json_painotukset,
        )


class TyontekijatiedotMaaraaikaisetFilterTests(TestCase):
    fixtures = ["fixture_basics"]

    def test_filter_includes_fixed_term_relationships_and_preserves_date_boundaries(self):
        organisaatio = Organisaatio.objects.create(
            nimi="Testiorganisaatio",
            y_tunnus="1234567-8",
            organisaatio_oid="1.2.246.562.10.99999999999",
            kunta_koodi="091",
            postiosoite="Testikatu 1",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            integraatio_organisaatio=[],
        )
        henkilo = Henkilo.objects.create(
            henkilo_oid="1.2.246.562.24.99999999999999999999",
            etunimet="Testi",
            kutsumanimi="Testi",
            sukunimi="Työntekijä",
        )
        tyontekija = Tyontekija.objects.create(henkilo=henkilo, vakajarjestaja=organisaatio, lahdejarjestelma="20")
        toimipaikka = Toimipaikka.objects.create(
            vakajarjestaja=organisaatio,
            nimi="Testitoimipaikka",
            kayntiosoite="Testikatu 2",
            kayntiosoite_postinumero="00100",
            kayntiosoite_postitoimipaikka="Helsinki",
            postiosoite="Testikatu 2",
            postinumero="00100",
            postitoimipaikka="Helsinki",
            kunta_koodi="091",
            puhelinnumero="091234567",
            sahkopostiosoite="testitoimipaikka@example.com",
            kasvatusopillinen_jarjestelma_koodi="1",
            toimintamuoto_koodi="1",
            toimintakieli_koodi=["fi"],
            jarjestamismuoto_koodi=["1"],
            varhaiskasvatuspaikat=10,
            alkamis_pvm=datetime.date(2020, 1, 1),
            lahdejarjestelma="20",
        )
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=organisaatio,
            toimipaikka=None,
            target_date=datetime.date(2026, 8, 10),
            target_date_secondary=datetime.date(2026, 8, 20),
        )
        relationships = {
            "qualifying": (datetime.date(2026, 8, 10), datetime.date(2026, 8, 20), TYOSUHDE_KOODI_MAARAAIKAINEN),
            "secondary_date_boundary": (
                datetime.date(2026, 8, 20),
                datetime.date(2026, 8, 20),
                TYOSUHDE_KOODI_MAARAAIKAINEN,
            ),
            "permanent": (datetime.date(2026, 8, 10), None, "1"),
            "starts_after_range": (datetime.date(2026, 8, 21), None, TYOSUHDE_KOODI_MAARAAIKAINEN),
            "ends_before_range": (datetime.date(2026, 8, 1), datetime.date(2026, 8, 9), TYOSUHDE_KOODI_MAARAAIKAINEN),
        }
        created_relationships = {}
        for name, (start_date, end_date, relationship_type) in relationships.items():
            palvelussuhde = Palvelussuhde.objects.create(
                tyontekija=tyontekija,
                tyosuhde_koodi=relationship_type,
                tyoaika_koodi="1",
                tutkinto_koodi="381241",
                tyoaika_viikossa=Decimal("10.00"),
                alkamis_pvm=start_date,
                paattymis_pvm=end_date,
                lahdejarjestelma="20",
            )
            Tyoskentelypaikka.objects.create(
                palvelussuhde=palvelussuhde,
                toimipaikka=toimipaikka,
                tehtavanimike_koodi="84724",
                kelpoisuus_kytkin=False,
                kiertava_tyontekija_kytkin=False,
                alkamis_pvm=start_date,
                paattymis_pvm=end_date,
                lahdejarjestelma="20",
            )
            created_relationships[name] = palvelussuhde

        generator = TyontekijatiedotMaaraaikaisetVoimassaReportGenerator(report)
        filtered_ids = set(
            generator._get_tyontekijatiedot_queryset(generator._get_palvelussuhde_filter()).values_list("id", flat=True)
        )

        self.assertEqual(
            filtered_ids,
            {
                created_relationships["qualifying"].id,
                created_relationships["secondary_date_boundary"].id,
            },
        )


class S3UploadTests(SimpleTestCase):
    def test_shared_upload_does_not_override_bucket_encryption(self):
        client = S3Client.__new__(S3Client)
        client.client = mock.Mock()

        with tempfile.NamedTemporaryFile() as file:
            client.upload_fileobj(file.name, "reports", "report.json.gz")

        client.client.upload_fileobj.assert_called_once_with(mock.ANY, "reports", "report.json.gz")

    def test_tyontekijatiedot_maaraaikaiset_artifact_names_are_report_specific(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value)

        self.assertEqual(
            get_tyontekijatiedot_json_nimet(report),
            {
                "object": "massahaut/123/tyontekijatiedot_maaraaikaiset_voimassa.json.gz",
                "access_object": "massahaut/123/tyontekijatiedot_maaraaikaiset_voimassa.access.json.gz",
                "local": f"{settings.EXCEL_PATH}massahaku_123_tyontekijatiedot_maaraaikaiset_voimassa.json.gz",
                "access_local": f"{settings.EXCEL_PATH}massahaku_123_tyontekijatiedot_maaraaikaiset_voimassa.access.json.gz",
            },
        )

    def test_tyontekijatiedot_voimassa_artifact_names_are_report_specific(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)

        self.assertEqual(
            get_tyontekijatiedot_json_nimet(report),
            {
                "object": "massahaut/123/tyontekijatiedot_voimassa.json.gz",
                "access_object": "massahaut/123/tyontekijatiedot_voimassa.access.json.gz",
                "local": f"{settings.EXCEL_PATH}massahaku_123_tyontekijatiedot_voimassa.json.gz",
                "access_local": f"{settings.EXCEL_PATH}massahaku_123_tyontekijatiedot_voimassa.access.json.gz",
            },
        )

    def test_toimipaikat_artifact_has_no_access_sidecar(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TOIMIPAIKAT_VOIMASSA.value)

        self.assertEqual(
            get_toimipaikat_json_nimet(report),
            {
                "object": "massahaut/123/toimipaikat_voimassa.json.gz",
                "local": f"{settings.EXCEL_PATH}massahaku_123_toimipaikat_voimassa.json.gz",
            },
        )

    def test_tyontekijatiedot_s3_cleanup_attempts_both_json_artifacts(self):
        report = SimpleNamespace(id=123, report_type="TYONTEKIJATIEDOT_VOIMASSA")
        client = mock.Mock()
        client.delete_file.side_effect = [False, True]

        self.assertFalse(_delete_tyontekijatiedot_s3_artifacts(client, report))

        self.assertEqual(client.delete_file.call_count, 2)

    def test_toimipaikat_s3_cleanup_deletes_only_json_artifact(self):
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TOIMIPAIKAT_VOIMASSA.value)
        client = mock.Mock()

        self.assertTrue(_delete_toimipaikat_s3_artifacts(client, report))

        client.delete_file.assert_called_once_with("massahaut/123/toimipaikat_voimassa.json.gz")


class LocalReportCleanupTests(SimpleTestCase):
    @staticmethod
    def _report():
        return mock.Mock(id=123, report_type="TYONTEKIJATIEDOT_VOIMASSA")

    def _delete_report(self, report, temp_dir):
        with (
            override_settings(EXCEL_PATH=f"{temp_dir}/", PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, ENVIRONMENT_TYPE=None),
            mock.patch("varda.excel_export.storage.S3Client", return_value=None),
            mock.patch("varda.excel_export.storage.Z8_ExcelReport.objects.filter", return_value=[report]),
        ):
            delete_excel_reports_earlier_than(datetime.datetime.now())

    def test_cleanup_does_not_instantiate_s3_client(self):
        with (
            override_settings(PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, ENVIRONMENT_TYPE=None),
            mock.patch("varda.excel_export.storage.S3Client") as client_class,
            mock.patch("varda.excel_export.storage.Z8_ExcelReport.objects.filter", return_value=[]),
        ):
            delete_excel_reports_earlier_than(datetime.datetime.now())

        client_class.assert_not_called()

    def test_missing_excel_deletes_json_artifacts_but_retains_ordinary_report(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            for path in (
                get_tyontekijatiedot_json_nimet(report)["local"],
                get_tyontekijatiedot_json_nimet(report)["access_local"],
            ):
                open(path, "w").close()

            with self.assertLogs("varda.excel_export.storage", level="ERROR") as logs:
                self._delete_report(report, temp_dir)

            self.assertFalse(os.path.exists(get_tyontekijatiedot_json_nimet(report)["local"]))
            self.assertFalse(os.path.exists(get_tyontekijatiedot_json_nimet(report)["access_local"]))
            report.delete.assert_not_called()
            self.assertEqual(logs.output, ["ERROR:varda.excel_export.storage:Excel artifact does not exist for report 123"])

    def test_existing_excel_deletes_ordinary_report(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            excel_path = get_excel_local_file_path(report)
            open(excel_path, "w").close()
            self._delete_report(report, temp_dir)
            self.assertFalse(os.path.exists(excel_path))
            report.delete.assert_called_once_with()

    def test_missing_json_artifact_does_not_prevent_other_json_cleanup(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            access_path = get_tyontekijatiedot_json_nimet(report)["access_local"]
            open(access_path, "w").close()

            self._delete_report(report, temp_dir)

            self.assertFalse(os.path.exists(access_path))

    def test_historical_puutteelliset_excel_only_reports_are_deletable(self):
        report_types = (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        )
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            for report_type in report_types:
                report = mock.Mock(id=123, report_type=report_type, filename=f"historical-{report_type}.xlsx")
                names = get_puutteelliset_json_nimet(report)
                excel_path = get_excel_local_file_path(report)
                open(excel_path, "w").close()

                self._delete_report(report, temp_dir)

                self.assertFalse(os.path.exists(excel_path))
                self.assertFalse(os.path.exists(names["local"]))
                self.assertFalse(os.path.exists(names["access_local"]))
                report.delete.assert_called_once_with()

    def test_missing_excel_is_idempotent_only_for_puutteelliset_reports(self):
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            for report_type in (
                ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
                ExcelReportType.PUUTTEELLISET_LAPSI.value,
                ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
            ):
                report = mock.Mock(id=123, report_type=report_type, filename=f"missing-{report_type}.xlsx")
                self._delete_report(report, temp_dir)
                report.delete.assert_called_once_with()

    def test_filesystem_error_prevents_puutteelliset_report_deletion(self):
        report = mock.Mock(
            id=123,
            report_type=ExcelReportType.PUUTTEELLISET_LAPSI.value,
            filename="broken.xlsx",
        )
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            excel_path = get_excel_local_file_path(report)
            open(excel_path, "w").close()
            original_remove = os.remove

            def remove_file(path):
                if path == excel_path:
                    raise OSError("read-only")
                return original_remove(path)

            with mock.patch("varda.excel_export.storage.os.remove", side_effect=remove_file):
                self._delete_report(report, temp_dir)
        report.delete.assert_not_called()

    def test_filesystem_error_prevents_ordinary_report_deletion(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            excel_path = get_excel_local_file_path(report)
            open(excel_path, "w").close()
            original_remove = os.remove

            def remove_file(path):
                if path == excel_path:
                    raise OSError("read-only")
                return original_remove(path)

            with mock.patch("varda.excel_export.storage.os.remove", side_effect=remove_file):
                self._delete_report(report, temp_dir)
        report.delete.assert_not_called()

    def test_puutteelliset_s3_cleanup_allows_missing_json_objects(self):
        for report_type in (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        ):
            client = mock.Mock()
            client.delete_file.return_value = True
            report = mock.Mock(id=123, report_type=report_type)
            self.assertTrue(_delete_puutteelliset_s3_artifacts(client, report))
            expected_calls = 1 if report_type == ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value else 2
            self.assertEqual(client.delete_file.call_count, expected_calls)

    def test_cleanup_removes_maaraaikaiset_json_artifacts(self):
        report = mock.Mock(
            id=123,
            report_type=ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
        )
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            for path in (
                get_tyontekijatiedot_json_nimet(report)["local"],
                get_tyontekijatiedot_json_nimet(report)["access_local"],
            ):
                open(path, "w").close()

            self._delete_report(report, temp_dir)

            self.assertFalse(os.path.exists(get_tyontekijatiedot_json_nimet(report)["local"]))
            self.assertFalse(os.path.exists(get_tyontekijatiedot_json_nimet(report)["access_local"]))

    def test_cleanup_removes_toimipaikat_json_artifact(self):
        report = mock.Mock(id=123, report_type=ExcelReportType.TOIMIPAIKAT_VOIMASSA.value)
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            path = get_toimipaikat_json_nimet(report)["local"]
            open(path, "w").close()

            self._delete_report(report, temp_dir)

            self.assertFalse(os.path.exists(path))

    def test_successful_cleanup_deletes_report_record(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            for path in (
                get_excel_local_file_path(report),
                get_tyontekijatiedot_json_nimet(report)["local"],
                get_tyontekijatiedot_json_nimet(report)["access_local"],
            ):
                open(path, "w").close()

            self._delete_report(report, temp_dir)

            report.delete.assert_called_once_with()


class S3ReportCleanupTests(SimpleTestCase):
    def test_vakatiedot_s3_cleanup_attempts_both_artifacts_on_first_failure(self):
        report = mock.Mock(id=123, report_type=ExcelReportType.VAKATIEDOT_VOIMASSA.value)
        client = mock.Mock()
        client.delete_file.side_effect = [False, True]

        self.assertFalse(_delete_vakatiedot_s3_artifacts(client, report))
        client.delete_file.assert_has_calls(
            [
                mock.call("massahaut/123/vakatiedot_voimassa.json.gz"),
                mock.call("massahaut/123/vakatiedot_voimassa.access.json.gz"),
            ]
        )
        self.assertEqual(client.delete_file.call_count, 2)

    def test_historical_maksutieto_report_without_json_artifacts_is_deleted(self):
        report = mock.Mock(
            id=123,
            report_type=ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value,
            filename="report.xlsx",
            s3_object_path="reports/",
        )
        client = S3Client.__new__(S3Client)
        client.bucket_name = "test-bucket"
        client.client = mock.Mock()
        client.client.delete_object.return_value = {}

        with (
            override_settings(PRODUCTION_ENV=True, QA_ENV=False, DEV_ENV=False, ENVIRONMENT_TYPE=None),
            mock.patch("varda.excel_export.storage.S3Client", return_value=client),
            mock.patch("varda.excel_export.storage.Z8_ExcelReport.objects.filter", return_value=[report]),
        ):
            delete_excel_reports_earlier_than(datetime.datetime.now())

        self.assertEqual(client.client.delete_object.call_count, 3)
        self.assertEqual(
            {call.kwargs["Key"] for call in client.client.delete_object.call_args_list},
            {
                "reports/report.xlsx",
                "massahaut/123/maksutieto_puuttuu_lapsi.json.gz",
                "massahaut/123/maksutieto_puuttuu_lapsi.access.json.gz",
            },
        )
        report.delete.assert_called_once_with()

    def test_s3_error_prevents_historical_report_deletion(self):
        report = mock.Mock(
            id=123,
            report_type=ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value,
            filename="report.xlsx",
            s3_object_path="reports/",
        )
        client = S3Client.__new__(S3Client)
        client.bucket_name = "test-bucket"
        client.client = mock.Mock()
        client.client.delete_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "denied"}},
            "DeleteObject",
        )

        with (
            override_settings(PRODUCTION_ENV=True, QA_ENV=False, DEV_ENV=False, ENVIRONMENT_TYPE=None),
            mock.patch("varda.excel_export.storage.S3Client", return_value=client),
            mock.patch("varda.excel_export.storage.Z8_ExcelReport.objects.filter", return_value=[report]),
        ):
            delete_excel_reports_earlier_than(datetime.datetime.now())

        self.assertEqual(client.client.delete_object.call_count, 10)
        report.delete.assert_not_called()

    def test_vakatiedot_s3_cleanup_failure_retains_report(self):
        report = mock.Mock(
            id=123,
            report_type=ExcelReportType.VAKATIEDOT_VOIMASSA.value,
            filename="report.xlsx",
            s3_object_path="reports/",
        )
        client = S3Client.__new__(S3Client)
        client.bucket_name = "test-bucket"
        client.client = mock.Mock()

        def fail_access_artifact(**kwargs):
            if kwargs["Key"].endswith(".access.json.gz"):
                raise ClientError(
                    {"Error": {"Code": "AccessDenied", "Message": "denied"}},
                    "DeleteObject",
                )
            return {}

        client.client.delete_object.side_effect = fail_access_artifact

        with (
            override_settings(PRODUCTION_ENV=True, QA_ENV=False, DEV_ENV=False, ENVIRONMENT_TYPE=None),
            mock.patch("varda.excel_export.storage.S3Client", return_value=client),
            mock.patch("varda.excel_export.storage.Z8_ExcelReport.objects.filter", return_value=[report]),
        ):
            delete_excel_reports_earlier_than(datetime.datetime.now())

        report.delete.assert_not_called()


class TyontekijaReportDatabaseAliasTests(TestCase):
    def test_koodisto_query_uses_data_database_alias(self):
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=None,
            toimipaikka=None,
        )
        generator = _TestReportGenerator(report, data_db_alias="reader")

        queryset = mock.MagicMock()
        queryset.filter.return_value = queryset
        queryset.annotate.return_value = queryset
        queryset.values.return_value = queryset
        queryset.__iter__.return_value = iter(())

        with (
            mock.patch("varda.excel_export.base.Z2_Code.objects.using", return_value=queryset) as using_mock,
            mock.patch("varda.excel_export.base.Z2_Code.objects.filter", return_value=queryset),
        ):
            generator._get_koodisto_with_translations(Koodistot.tutkinto_koodit.value)

        using_mock.assert_called_once_with("reader")

    def test_tyontekija_queryset_prefetches_report_relationships(self):
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=SimpleNamespace(id=123),
            toimipaikka=None,
        )
        generator = TyontekijatiedotVoimassaReportGenerator(report, data_db_alias="reader")
        queryset = mock.MagicMock()
        queryset.filter.return_value = queryset
        queryset.distinct.return_value = queryset
        queryset.select_related.return_value = queryset
        queryset.prefetch_related.return_value = queryset
        queryset.order_by.return_value = queryset

        with mock.patch("varda.excel_export.reports.tyontekijatiedot.Palvelussuhde.objects.using", return_value=queryset):
            generator._get_tyontekijatiedot_queryset()

        prefetches = queryset.prefetch_related.call_args.args
        self.assertEqual(
            {prefetch.prefetch_through for prefetch in prefetches},
            {"tyoskentelypaikat", "pidemmatpoissaolot", "tyontekija__henkilo__tutkinnot"},
        )
        tyoskentelypaikka_prefetch = next(prefetch for prefetch in prefetches if prefetch.prefetch_through == "tyoskentelypaikat")
        self.assertIn("toimipaikka", tyoskentelypaikka_prefetch.queryset.query.select_related)


class TyontekijaReportJsonTests(SimpleTestCase):
    def test_tyontekijatiedot_json_groups_tyoskentelypaikat_and_poissaolot_without_multiplication(self):
        def related_manager(items):
            class RelatedManager:
                def all(self):
                    return self

                def filter(self, **kwargs):
                    return self

                def order_by(self, *args):
                    return self

                def __iter__(self):
                    return iter(items)

            return RelatedManager()

        organisaatio = SimpleNamespace(id=123)
        henkilo = SimpleNamespace(
            id=10,
            henkilo_oid="1.2.246.562.24.10000921949",
            etunimet="Ritva",
            sukunimi="Aaltio",
            henkilotunnus="encrypted",
            turvakielto=False,
            tutkinnot=related_manager(
                [
                    SimpleNamespace(
                        vakajarjestaja_id=123,
                        tutkinto_koodi="381241",
                        luonti_pvm=datetime.datetime(2024, 1, 1),
                    )
                ]
            ),
        )
        toimipaikka = SimpleNamespace(nimi="DH Elka", organisaatio_oid="1.2.246.562.10.45694690657", id=4492)
        tyoskentelypaikat = [
            SimpleNamespace(
                id=1541802,
                tunniste=None,
                kiertava_tyontekija_kytkin=False,
                toimipaikka=toimipaikka,
                tehtavanimike_koodi="84724",
                kelpoisuus_kytkin=False,
                alkamis_pvm=datetime.date(2023, 10, 19),
                paattymis_pvm=datetime.date(2026, 12, 31),
            ),
            SimpleNamespace(
                id=1541803,
                tunniste="wp-2",
                kiertava_tyontekija_kytkin=True,
                toimipaikka=None,
                tehtavanimike_koodi="84724",
                kelpoisuus_kytkin=True,
                alkamis_pvm=datetime.date(2023, 11, 19),
                paattymis_pvm=None,
            ),
        ]
        poissaolot = [
            SimpleNamespace(
                id=1867217,
                tunniste="1867217",
                alkamis_pvm=datetime.date(2023, 8, 29),
                paattymis_pvm=datetime.date(2025, 11, 17),
            ),
            SimpleNamespace(
                id=1867218,
                tunniste=None,
                alkamis_pvm=datetime.date(2024, 8, 29),
                paattymis_pvm=None,
            ),
        ]
        tyontekija = SimpleNamespace(
            id=46371,
            henkilo=henkilo,
            sahkopostiosoite="email-4811@example.com",
            lahdejarjestelma="20",
            tunniste="ty-46371",
        )
        palvelussuhde = SimpleNamespace(
            id=884240,
            tunniste=None,
            tyontekija=tyontekija,
            tyosuhde_koodi="1",
            tyoaika_koodi="1",
            tutkinto_koodi="381241",
            tyoaika_viikossa=Decimal("13.00"),
            alkamis_pvm=datetime.date(2023, 8, 22),
            paattymis_pvm=datetime.date(2026, 12, 31),
            tyoskentelypaikat=related_manager(tyoskentelypaikat),
            pidemmatpoissaolot=related_manager(poissaolot),
            _report_tyoskentelypaikat=tyoskentelypaikat,
            _report_pidemmatpoissaolot=poissaolot,
        )
        query = SimpleNamespace(iterator=lambda chunk_size: iter([palvelussuhde]))
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=organisaatio,
            toimipaikka=None,
            target_date=datetime.date(2026, 8, 10),
        )
        koodistot = {
            Koodistot.tutkinto_koodit.value: [{"code_value": "381241", "name": "Kasvatus- ja ohjausalan perustutkinto"}],
            Koodistot.tyosuhde_koodit.value: [{"code_value": "1", "name": "Toistaiseksi voimassaoleva"}],
            Koodistot.tyoaika_koodit.value: [{"code_value": "1", "name": "Kokoaikainen"}],
            Koodistot.tehtavanimike_koodit.value: [{"code_value": "84724", "name": "Varhaiskasvatuksen lastenhoitaja"}],
            Koodistot.lahdejarjestelma_koodit.value: [{"code_value": "20", "name": "Mepco Public"}],
        }

        with (
            mock.patch.object(TyontekijatiedotVoimassaReportGenerator, "_get_tyontekijatiedot_queryset", return_value=query),
            mock.patch.object(
                TyontekijatiedotVoimassaReportGenerator,
                "_get_koodisto_with_translations",
                side_effect=lambda koodisto: koodistot[koodisto],
            ),
            mock.patch("varda.excel_export.reports.tyontekijatiedot.decrypt_henkilotunnus", return_value="090593-6006"),
        ):
            generator = TyontekijatiedotVoimassaReportGenerator(report)
            report_data = load_tyontekijatiedot_data(generator, generator._get_palvelussuhde_filter())
            result = create_tyontekijatiedot_voimassa_json_from_data(report_data)

        tyontekija = result["tyontekijat"][0]
        palvelussuhde = tyontekija["palvelussuhteet"][0]
        self.assertEqual(len(result["tyontekijat"]), 1)
        self.assertEqual(tyontekija["tyontekija_id"], 46371)
        self.assertFalse(tyontekija["turvakielto"])
        self.assertEqual(palvelussuhde["viikkotyoaika"], 13.0)
        self.assertEqual(len(palvelussuhde["tyoskentelypaikat"]), 2)
        self.assertEqual(len(palvelussuhde["poissaolot"]), 2)
        self.assertEqual(palvelussuhde["tyoskentelypaikat"][0]["alkamis_pvm"], "2023-10-19")
        self.assertIsNone(palvelussuhde["tyoskentelypaikat"][1]["toimipaikka"])
        self.assertEqual(report_data["tyontekijat"][0]["tyontekija"]["tunniste"], "ty-46371")


class TyontekijatiedotVoimassaSnapshotTests(TransactionTestCase):
    @override_settings(READER_DB=DEFAULT_DB_ALIAS)
    def test_tyontekijatiedot_voimassa_snapshot_uses_repeatable_read(self):
        with _massahaku_snapshot(settings.READER_DB):
            with connections[settings.READER_DB].cursor() as cursor:
                cursor.execute("SHOW TRANSACTION ISOLATION LEVEL")
                isolation_level = cursor.fetchone()[0]

        self.assertEqual(isolation_level, "repeatable read")


class PuutteellisetSnapshotRoutingTests(_PuutteellisetMassahakuMixin, TransactionTestCase):

    @override_settings(READER_DB=DEFAULT_DB_ALIAS)
    def test_puutteelliset_loader_queries_reader_inside_snapshot(self):
        report = self._report(ExcelReportType.PUUTTEELLISET_LAPSI.value)
        generator = REPORT_GENERATORS[report.report_type](report, data_db_alias=settings.READER_DB)
        reader_connection = connections[settings.READER_DB]
        with _massahaku_snapshot(settings.READER_DB):
            self.assertTrue(reader_connection.in_atomic_block)
            with reader_connection.cursor() as cursor:
                cursor.execute("SHOW TRANSACTION ISOLATION LEVEL")
                self.assertEqual(cursor.fetchone()[0], "repeatable read")
            with CaptureQueriesContext(reader_connection) as queries:
                data = load_puutteelliset_data(generator)
        self.assertTrue(data["entries"])
        captured_queries = list(queries)
        self.assertTrue(any("varda_lapsi" in query["sql"] for query in captured_queries))
        self.assertTrue(any("varda_henkilo" in query["sql"] for query in captured_queries))


class MassExcelReportTaskTests(TestCase):
    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_generates_all_puutteelliset_types_from_snapshot_data(self):
        events = []
        for report_type in (
            ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value,
            ExcelReportType.PUUTTEELLISET_LAPSI.value,
            ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value,
        ):
            report = SimpleNamespace(
                id=123,
                status=ReportStatus.PENDING.value,
                report_type=report_type,
                save=mock.Mock(side_effect=lambda **kwargs: events.append(f"status:{report.status}")),
            )
            report_data = {"entries": [], "excel_rows": [], "henkilo_id_oid_set": set()}
            generator_mock = mock.Mock()
            generator = generator_mock.return_value
            generator.generate.side_effect = lambda: events.append("render")
            with (
                mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
                mock.patch("varda.excel_export._massahaku_snapshot") as snapshot_mock,
                mock.patch("varda.excel_export.load_puutteelliset_data") as load_mock,
                mock.patch("varda.excel_export.create_puutteelliset_json_from_data", return_value={"entries": []}),
                mock.patch("varda.excel_export.store_puutteelliset_json") as store_mock,
                mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {report_type: generator_mock}),
            ):
                using_mock.return_value.filter.return_value.first.return_value = report
                snapshot_mock.return_value.__enter__.side_effect = lambda: events.append("begin")
                snapshot_mock.return_value.__exit__.side_effect = lambda *args: events.append("commit")
                load_mock.side_effect = lambda *args: (events.append("load") or report_data)
                store_mock.side_effect = lambda *args: events.append("store")
                create_mass_excel_report_task.run(report.id)
            snapshot_mock.assert_called_once_with(settings.READER_DB)
            self.assertIs(generator.report_data, report_data)
        self.assertEqual(
            events,
            [
                "status:CREATING",
                "begin",
                "load",
                "commit",
                "store",
                "render",
                "status:CREATING",
                "begin",
                "load",
                "commit",
                "store",
                "render",
                "status:CREATING",
                "begin",
                "load",
                "commit",
                "store",
                "render",
            ],
        )

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_uses_writer_control_record_and_reader_generator(self):
        report_id = 123
        report = mock.Mock(status=ReportStatus.PENDING.value, report_type=REPORT_TYPE)
        generator_mock = mock.Mock()

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {REPORT_TYPE: generator_mock}),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            generator = generator_mock.return_value

            create_mass_excel_report_task.run(report_id)

        using_mock.assert_called_once_with(DEFAULT_DB_ALIAS)
        using_mock.return_value.filter.assert_called_once_with(id=report_id)
        generator_mock.assert_called_once_with(report, data_db_alias="reader")
        generator.generate.assert_called_once_with()

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_generates_tyontekija_json_snapshot(self):
        report_id = 123
        report_type = ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value
        report = SimpleNamespace(
            id=report_id,
            status=ReportStatus.PENDING.value,
            report_type=report_type,
            save=mock.Mock(side_effect=lambda **kwargs: events.append(f"status -> {report.status}")),
        )
        report_data = {
            "tyontekijat": [],
            "koodistot": {koodisto.value: [] for koodisto in Koodistot},
            "henkilo_id_oid_set": set(),
        }
        json_data = {"raportti": "TYONTEKIJATIEDOT_VOIMASSA", "schema_version": 1, "tyontekijat": []}
        events = []
        generator_mock = mock.Mock()

        @mock.patch("varda.excel_export._massahaku_snapshot")
        def run_task(snapshot_mock):
            snapshot_mock.return_value.__enter__.side_effect = lambda: events.append("begin")
            snapshot_mock.return_value.__exit__.side_effect = lambda *args: events.append("commit")
            return create_mass_excel_report_task.run(report_id)

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch("varda.excel_export.load_tyontekijatiedot_data", return_value=report_data) as json_mock,
            mock.patch("varda.excel_export.store_tyontekijatiedot_json") as store_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {report_type: generator_mock}),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            json_mock.side_effect = lambda *args, **kwargs: (events.append("load") or report_data)
            store_mock.side_effect = lambda *args, **kwargs: events.append("store")
            generator_mock.return_value.generate.side_effect = lambda *args, **kwargs: events.append("render")

            run_task()

        json_mock.assert_called_once_with(generator_mock.return_value, generator_mock.return_value._get_palvelussuhde_filter())
        store_mock.assert_called_once_with(report, json_data, mock.ANY)
        self.assertFalse(hasattr(report, "json_data"))
        generator_mock.assert_called_once_with(report, data_db_alias="reader")
        generator_mock.return_value.generate.assert_called_once_with()
        self.assertEqual(events, ["status -> CREATING", "begin", "load", "commit", "store", "render"])

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_generates_toimipaikat_json_and_excel_from_shared_data(self):
        report_id = 123
        report_type = ExcelReportType.TOIMIPAIKAT_VOIMASSA.value
        report = SimpleNamespace(
            id=report_id,
            status=ReportStatus.PENDING.value,
            report_type=report_type,
            save=mock.Mock(side_effect=lambda **kwargs: events.append(f"status -> {report.status}")),
        )
        report_data = {"toimipaikat": [], "koodistot": {}}
        json_data = {"raportti": report_type, "schema_version": 1, "toimipaikat": []}
        events = []
        generator_mock = mock.Mock()

        @mock.patch("varda.excel_export._massahaku_snapshot")
        def run_task(snapshot_mock):
            snapshot_mock.return_value.__enter__.side_effect = lambda: events.append("begin")
            snapshot_mock.return_value.__exit__.side_effect = lambda *args: events.append("commit")
            return create_mass_excel_report_task.run(report_id)

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch("varda.excel_export.load_toimipaikat_voimassa_data", return_value=report_data) as load_mock,
            mock.patch("varda.excel_export.create_toimipaikat_voimassa_json_from_data", return_value=json_data),
            mock.patch("varda.excel_export.store_toimipaikat_json") as store_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {report_type: generator_mock}),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            load_mock.side_effect = lambda *args, **kwargs: (events.append("load") or report_data)
            store_mock.side_effect = lambda *args, **kwargs: events.append("store")
            generator_mock.return_value.generate.side_effect = lambda: events.append("render")

            run_task()

        generator_mock.assert_called_once_with(report, data_db_alias="reader")
        load_mock.assert_called_once_with(generator_mock.return_value)
        store_mock.assert_called_once_with(report, json_data)
        self.assertIs(generator_mock.return_value.report_data, report_data)
        generator_mock.return_value.generate.assert_called_once_with()
        self.assertEqual(events, ["status -> CREATING", "begin", "load", "commit", "store", "render"])

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_generates_maksutieto_json_and_excel_from_shared_data(self):
        report_type = ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value
        report = SimpleNamespace(
            id=123,
            status=ReportStatus.PENDING.value,
            report_type=report_type,
            save=mock.Mock(),
        )
        report_data = {"lapset": [], "henkilo_id_oid_set": set()}
        json_data = {"raportti": report_type, "schema_version": 1, "lapset": []}
        events = []
        generator_mock = mock.Mock()

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch("varda.excel_export._massahaku_snapshot") as snapshot_mock,
            mock.patch("varda.excel_export.load_maksutieto_puuttuu_lapsi_data", return_value=report_data) as load_mock,
            mock.patch("varda.excel_export.create_maksutieto_puuttuu_lapsi_json_from_data", return_value=json_data),
            mock.patch("varda.excel_export.store_maksutieto_puuttuu_json") as store_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {report_type: generator_mock}),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            snapshot_mock.return_value.__enter__.side_effect = lambda: events.append("begin")
            snapshot_mock.return_value.__exit__.side_effect = lambda *args: events.append("commit")
            load_mock.side_effect = lambda *args: (events.append("load") or report_data)
            store_mock.side_effect = lambda *args: events.append("store")
            generator_mock.return_value.generate.side_effect = lambda: events.append("render")

            create_mass_excel_report_task.run(report.id)

        generator_mock.assert_called_once_with(report, data_db_alias="reader")
        load_mock.assert_called_once_with(generator_mock.return_value)
        store_mock.assert_called_once_with(report, json_data, set())
        self.assertIs(generator_mock.return_value.report_data, report_data)
        self.assertEqual(events, ["begin", "load", "commit", "store", "render"])

    def test_tyontekijatiedot_json_snapshot_is_gzip_artifact_not_database_data(self):
        json_data = {"raportti": "TYONTEKIJATIEDOT_VOIMASSA", "schema_version": 1, "tyontekijat": []}
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
        access_data = {(10, "1.2.246.562.10.1")}

        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(EXCEL_PATH=f"{temp_dir}/", PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, ENVIRONMENT_TYPE=None),
        ):
            store_tyontekijatiedot_json(report, json_data, access_data)

            artifact_path = get_tyontekijatiedot_json_nimet(report)["local"]
            self.assertTrue(os.path.exists(artifact_path))
            self.assertEqual(os.stat(artifact_path).st_mode & 0o777, 0o600)
            self.assertEqual(read_tyontekijatiedot_json(report), json_data)
            self.assertEqual(read_tyontekijatiedot_json_access(report), list(access_data))
            self.assertTrue(os.path.exists(get_tyontekijatiedot_json_nimet(report)["access_local"]))

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_uses_maaraaikaiset_generator_and_shared_data(self):
        report = SimpleNamespace(
            id=123,
            status=ReportStatus.PENDING.value,
            report_type=ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
            save=mock.Mock(),
        )
        report_data = {
            "tyontekijat": [],
            "koodistot": {koodisto.value: [] for koodisto in Koodistot},
            "henkilo_id_oid_set": set(),
        }
        json_data = {
            "raportti": ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
            "schema_version": 1,
            "tyontekijat": [],
        }
        generator_mock = mock.Mock()

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch("varda.excel_export._massahaku_snapshot"),
            mock.patch("varda.excel_export.load_tyontekijatiedot_data", return_value=report_data) as load_mock,
            mock.patch("varda.excel_export.create_tyontekijatiedot_json_from_data", return_value=json_data),
            mock.patch("varda.excel_export.store_tyontekijatiedot_json") as store_mock,
            mock.patch.dict(
                "varda.excel_export.REPORT_GENERATORS",
                {ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value: generator_mock},
            ),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            create_mass_excel_report_task.run(report.id)

        generator_mock.assert_called_once_with(report, data_db_alias="reader")
        load_mock.assert_called_once_with(generator_mock.return_value, generator_mock.return_value._get_palvelussuhde_filter())
        store_mock.assert_called_once_with(report, json_data, mock.ANY)
        self.assertIs(generator_mock.return_value.report_data, report_data)
        generator_mock.return_value.generate.assert_called_once_with()

    def test_tyontekijatiedot_maaraaikaiset_json_snapshot_round_trip(self):
        json_data = {
            "raportti": ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
            "schema_version": 1,
            "tyontekijat": [],
        }
        report = SimpleNamespace(
            id=123,
            report_type=ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value,
        )
        access_data = {(10, "1.2.246.562.10.1")}

        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(EXCEL_PATH=f"{temp_dir}/", PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=True, ENVIRONMENT_TYPE=None),
        ):
            store_tyontekijatiedot_json(report, json_data, access_data)

            self.assertEqual(read_tyontekijatiedot_json(report), json_data)
            self.assertEqual(read_tyontekijatiedot_json_access(report), list(access_data))

    def test_tyontekijatiedot_json_snapshot_is_uploaded_to_report_bucket(self):
        json_data = {"raportti": "TYONTEKIJATIEDOT_VOIMASSA", "schema_version": 1, "tyontekijat": []}
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
        access_data = {(10, "1.2.246.562.10.1")}

        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(
                EXCEL_PATH=f"{temp_dir}/",
                PRODUCTION_ENV=False,
                QA_ENV=False,
                DEV_ENV=True,
                ENVIRONMENT_TYPE="env-varda-prod",
                S3_EXCEL_REPORTS="excel-reports",
            ),
            mock.patch("varda.excel_export.storage.S3Client") as client_class,
        ):
            client_class.return_value.upload_fileobj.return_value = True

            store_tyontekijatiedot_json(report, json_data, access_data)

            self.assertEqual(client_class.call_count, 2)
            client_class.assert_any_call("dev-excel-reports")
            client_class.return_value.upload_fileobj.assert_any_call(
                mock.ANY,
                "dev-excel-reports",
                get_tyontekijatiedot_json_nimet(report)["object"],
            )
            client_class.return_value.upload_fileobj.assert_any_call(
                mock.ANY,
                "dev-excel-reports",
                get_tyontekijatiedot_json_nimet(report)["access_object"],
            )
            self.assertFalse(os.path.exists(get_tyontekijatiedot_json_nimet(report)["local"]))

    def test_tyontekijatiedot_json_snapshot_uses_environment_report_buckets(self):
        json_data = {"raportti": "TYONTEKIJATIEDOT_VOIMASSA", "schema_version": 1, "tyontekijat": []}
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
        access_data = {(10, "1.2.246.562.10.1")}

        environments = (
            ("dev", {"PRODUCTION_ENV": False, "QA_ENV": False, "DEV_ENV": True, "ENVIRONMENT_TYPE": "env-varda-prod"}),
            ("qa", {"PRODUCTION_ENV": False, "QA_ENV": True, "DEV_ENV": False, "ENVIRONMENT_TYPE": "env-varda-testing"}),
            ("prod", {"PRODUCTION_ENV": True, "QA_ENV": False, "DEV_ENV": False, "ENVIRONMENT_TYPE": "env-varda-prod"}),
        )
        with tempfile.TemporaryDirectory() as temp_dir, mock.patch("varda.excel_export.storage.S3Client") as client_class:
            client_class.return_value.upload_fileobj.return_value = True
            for environment, settings_override in environments:
                with (
                    self.subTest(environment=environment),
                    override_settings(
                        EXCEL_PATH=f"{temp_dir}/",
                        S3_EXCEL_REPORTS="excel-reports",
                        **settings_override,
                    ),
                ):
                    store_tyontekijatiedot_json(report, json_data, access_data)

                self.assertEqual(client_class.call_args_list[-2].args, (f"{environment}-excel-reports",))
                self.assertEqual(client_class.call_args_list[-1].args, (f"{environment}-excel-reports",))

    def test_tyontekijatiedot_json_snapshot_uses_local_storage_without_s3(self):
        json_data = {"raportti": "TYONTEKIJATIEDOT_VOIMASSA", "schema_version": 1, "tyontekijat": []}
        report = SimpleNamespace(id=123, report_type=ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value)
        access_data = {(10, "1.2.246.562.10.1")}

        with (
            tempfile.TemporaryDirectory() as temp_dir,
            override_settings(
                EXCEL_PATH=f"{temp_dir}/",
                PRODUCTION_ENV=False,
                QA_ENV=False,
                DEV_ENV=True,
                ENVIRONMENT_TYPE=None,
            ),
            mock.patch("varda.excel_export.storage.S3Client") as client_class,
        ):
            store_tyontekijatiedot_json(report, json_data, access_data)

            self.assertEqual(read_tyontekijatiedot_json(report), json_data)
            self.assertEqual(read_tyontekijatiedot_json_access(report), list(access_data))
            client_class.assert_not_called()

    def test_mass_excel_report_task_does_not_generate_non_pending_report(self):
        report_id = 123
        report = mock.Mock(status=ReportStatus.FINISHED.value, report_type=REPORT_TYPE)
        generator_mock = mock.Mock()

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {REPORT_TYPE: generator_mock}),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report

            create_mass_excel_report_task.run(report_id)

        using_mock.assert_called_once_with(DEFAULT_DB_ALIAS)
        using_mock.return_value.filter.assert_called_once_with(id=report_id)
        generator_mock.assert_not_called()

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_marks_report_failed_on_database_error(self):
        report_id = 123
        report = mock.Mock(status=ReportStatus.PENDING.value, report_type=REPORT_TYPE)
        generator_mock = mock.Mock()

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {REPORT_TYPE: generator_mock}),
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            generator_mock.return_value.generate.side_effect = DatabaseError("reader unavailable")

            with self.assertRaises(DatabaseError):
                create_mass_excel_report_task.run(report_id)

        using_mock.assert_called_once_with(DEFAULT_DB_ALIAS)
        generator_mock.assert_called_once_with(report, data_db_alias="reader")
        generator_mock.return_value.generate.assert_called_once_with()
        self.assertEqual(report.status, ReportStatus.FAILED.value)
        report.save.assert_called_once_with(using=DEFAULT_DB_ALIAS)

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_logs_database_error_without_sensitive_data(self):
        report_id = 123
        encrypted_password = "encrypted-report-password"
        report = mock.Mock(status=ReportStatus.PENDING.value, id=report_id, password=encrypted_password, report_type=REPORT_TYPE)
        generator_mock = mock.Mock()

        with (
            mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock,
            mock.patch.dict("varda.excel_export.REPORT_GENERATORS", {REPORT_TYPE: generator_mock}),
            mock.patch("varda.excel_export.logger") as logger_mock,
        ):
            using_mock.return_value.filter.return_value.first.return_value = report
            generator_mock.return_value.generate.side_effect = DatabaseError("reader unavailable")

            with self.assertRaises(DatabaseError):
                create_mass_excel_report_task.run(report_id)

        log_message = str(logger_mock.exception.call_args)
        self.assertIn(str(report_id), log_message)
        self.assertIn("Mass Excel report generation failed", log_message)
        self.assertNotIn(encrypted_password, log_message)

    @override_settings(READER_DB="reader")
    def test_mass_excel_report_task_marks_unknown_report_type_failed(self):
        report_id = 123
        report = mock.Mock(status=ReportStatus.PENDING.value, id=report_id, report_type="UNKNOWN_REPORT_TYPE")

        with mock.patch("varda.excel_export.Z8_ExcelReport.objects.using") as using_mock:
            using_mock.return_value.filter.return_value.first.return_value = report

            create_mass_excel_report_task.run(report_id)

        self.assertEqual(report.status, ReportStatus.FAILED.value)
        report.save.assert_called_once_with(using=DEFAULT_DB_ALIAS)

    def test_tyontekijatiedot_primary_query_uses_data_database_alias(self):
        report = SimpleNamespace(
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=SimpleNamespace(id=123),
            toimipaikka=None,
            target_date=None,
        )
        generator = TyontekijatiedotVoimassaReportGenerator(report, data_db_alias="reader")

        queryset = mock.MagicMock()
        queryset.filter.return_value = queryset
        queryset.distinct.return_value = queryset
        queryset.select_related.return_value = queryset
        queryset.prefetch_related.return_value = queryset
        queryset.order_by.return_value = queryset
        queryset.iterator.return_value = iter(())

        with (
            mock.patch(
                "varda.excel_export.reports.tyontekijatiedot.Palvelussuhde.objects.using", return_value=queryset
            ) as using_mock,
            mock.patch("varda.excel_export.reports.tyontekijatiedot.Palvelussuhde.objects.filter", return_value=queryset),
            mock.patch.object(generator, "_get_koodisto_with_translations", return_value=[]),
            mock.patch.object(generator, "_add_worksheet"),
            mock.patch.object(generator, "_write_headers"),
        ):
            generator._create_excel_report()

        using_mock.assert_called_once_with("reader")


class ReportGeneratorRegistryTests(SimpleTestCase):
    def test_every_report_type_has_generator(self):
        self.assertEqual(set(REPORT_GENERATORS), {report_type.value for report_type in ExcelReportType})


class VuosiraporttiPostgresDatabaseTests(_MaksutietoPuuttuuLapsiFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.organisaatio.alkamis_pvm = datetime.date(2020, 1, 1)
        self.organisaatio.save(update_fields=("alkamis_pvm",))
        self.annual_child = self._create_child("Annual child", self.organisaatio)
        self.annual_child.henkilo.syntyma_pvm = datetime.date(2020, 1, 1)
        self.annual_child.henkilo.save(update_fields=("syntyma_pvm",))
        self._add_vaka(self.annual_child, datetime.date(2026, 1, 1))
        self.annual_employee = Henkilo.objects.create(
            henkilo_oid="1.2.246.562.24.99999999990",
            etunimet="Annual employee",
            kutsumanimi="Annual employee",
            sukunimi="Testi",
        )
        self.annual_tyontekija = Tyontekija.objects.create(
            henkilo=self.annual_employee,
            vakajarjestaja=self.organisaatio,
            lahdejarjestelma="1",
        )
        self.annual_palvelussuhde = Palvelussuhde.objects.create(
            tyontekija=self.annual_tyontekija,
            tyosuhde_koodi=TYOSUHDE_KOODI_MAARAAIKAINEN,
            tyoaika_koodi="1",
            tyoaika_viikossa=Decimal("10.00"),
            alkamis_pvm=datetime.date(2026, 1, 1),
            paattymis_pvm=None,
            lahdejarjestelma="1",
        )
        Tyoskentelypaikka.objects.create(
            palvelussuhde=self.annual_palvelussuhde,
            toimipaikka=self.toimipaikka,
            tehtavanimike_koodi="84724",
            kelpoisuus_kytkin=False,
            kiertava_tyontekija_kytkin=False,
            alkamis_pvm=datetime.date(2026, 1, 1),
            paattymis_pvm=None,
            lahdejarjestelma="1",
        )

    def _report(self, subtype):
        return SimpleNamespace(
            id=999,
            language=SupportedLanguage.FI.value,
            admin_user_all_organizations=False,
            organisaatio=self.organisaatio,
            toimipaikka=None,
            report_subtype=subtype,
            target_date=datetime.date(2026, 12, 31),
            target_date_secondary=datetime.date(2026, 12, 31),
            _state=SimpleNamespace(fields_cache={}),
        )

    @staticmethod
    def _prepare_workbook(generator, path):
        generator.workbook = AutofitWorkbook(path, {"default_date_format": "d.m.yyyy"})
        generator.integer_format = generator.workbook.add_format()
        generator.integer_format.set_num_format(3)
        generator.float_format = generator.workbook.add_format()
        generator.float_format.set_num_format(4)
        generator.align_right_format = generator.workbook.add_format()
        generator.align_right_format.set_align("right")

    def _render(self, report, report_data, path):
        generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB, report_data=report_data)
        self._prepare_workbook(generator, path)
        generator._create_excel_report()
        generator.workbook.close()

    def _use_finnish_report_translations(self):
        labels = {
            T.EXCEL_VARHAISKASVATUSTIEDOT: "Varhaiskasvatustiedot",
            T.EXCEL_HENKILOSTOTIEDOT: "Henkilöstötiedot",
            T.EXCEL_TOIMIPAIKKA_PLURAL: "Toimipaikat",
            T.EXCEL_LAPSI_PLURAL: "Lapset",
            T.EXCEL_VARHAISKASVATUSSUHDE_PLURAL: "Varhaiskasvatussuhteet",
            T.EXCEL_TYONTEKIJA_PLURAL: "Työntekijät",
            T.EXCEL_TYONTEKIJA_BY_TEHTAVANIMIKE: "Työntekijät tehtävänimikkeittäin",
            T.EXCEL_FIXED_TERM_EMPLOYMENT: "Määräaikaiset työsuhteet",
        }
        for translation_key, label in labels.items():
            updated = Z2_CodeTranslation.objects.filter(
                code__code_value__contains=translation_key.value,
                language=SupportedLanguage.FI.value,
            ).update(name=label)
            self.assertGreater(updated, 0, translation_key.value)
        updated = Z2_CodeTranslation.objects.filter(
            code__code_value="84724",
            language=SupportedLanguage.FI.value,
        ).update(name="Varhaiskasvatuksen lastenhoitaja")
        self.assertGreater(updated, 0, "84724")

    def test_all_subtypes_load_real_postgres_data_and_render_expected_sheets(self):
        self._use_finnish_report_translations()
        expected_sheets = {
            ExcelReportSubtype.ALL.value: ["Varhaiskasvatustiedot", "Henkilöstötiedot"],
            ExcelReportSubtype.VARHAISKASVATUS.value: ["Varhaiskasvatustiedot"],
            ExcelReportSubtype.HENKILOSTO.value: ["Henkilöstötiedot"],
        }
        expected_sections = {
            ExcelReportSubtype.ALL.value: {"varhaiskasvatus", "henkilosto"},
            ExcelReportSubtype.VARHAISKASVATUS.value: {"varhaiskasvatus"},
            ExcelReportSubtype.HENKILOSTO.value: {"henkilosto"},
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            for subtype, sheets in expected_sheets.items():
                report = self._report(subtype)
                generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
                with _massahaku_snapshot(settings.READER_DB):
                    report_data = load_vuosiraportti_data(generator)
                json_data = create_vuosiraportti_json_from_data(report_data, report)
                path = os.path.join(temp_dir, f"{subtype}.xlsx")
                self._render(report, report_data, path)

                actual_sheets, rows = _read_xlsx_rows(path)
                self.assertEqual(actual_sheets, sheets)
                self.assertEqual(set(json_data["sections"]), expected_sections[subtype])
                self.assertTrue(all(rows[sheet] for sheet in sheets))

    def test_municipal_support_data_matches_ui_and_materialized_excel(self):
        self._use_finnish_report_translations()
        support_labels = {
            T.EXCEL_TUEN_HALLINTOPAATOKSET: "Tuen hallintopäätökset",
            T.EXCEL_TILASTOINTIPAIVAMAARA: "Tilastointipäivämäärä",
            T.EXCEL_TUKIPAATOSTIEDOT: "Tukipäätöstiedot",
            T.EXCEL_TUENTASO_TT01: "Tuen taso TT01",
            T.EXCEL_TUENTASO_TT02: "Tuen taso TT02",
            T.EXCEL_TUENTASO_TT03: "Tuen taso TT03",
        }
        for translation_key, label in support_labels.items():
            updated = Z2_CodeTranslation.objects.filter(
                code__code_value__contains=translation_key.value,
                language=SupportedLanguage.FI.value,
            ).update(name=label)
            self.assertGreater(updated, 0, translation_key.value)

        municipal = self._create_organization("1.2.246.562.10.99999999984", "1234567-2", "Kunta A")
        municipal.yritysmuoto = YRITYSMUOTO_KUNTA[0]
        municipal.alkamis_pvm = datetime.date(2020, 1, 1)
        municipal.save(update_fields=("yritysmuoto", "alkamis_pvm"))
        support_date = datetime.date(2026, 12, 31)
        for tuentaso_koodi, paatosmaara in (("TT01", 2), ("TT02", 3), ("TT03", 4)):
            Tukipaatos.objects.create(
                vakajarjestaja=municipal,
                paatosmaara=paatosmaara,
                yksityinen_jarjestaja=False,
                ikaryhma_koodi="IR01",
                tuentaso_koodi=tuentaso_koodi,
                tilastointi_pvm=support_date,
                lahdejarjestelma="1",
            )

        report = self._report(ExcelReportSubtype.VARHAISKASVATUS.value)
        report.organisaatio = municipal
        ui_generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
        with tempfile.TemporaryDirectory() as temp_dir:
            ui_path = os.path.join(temp_dir, "municipal-ui.xlsx")
            materialized_path = os.path.join(temp_dir, "municipal-materialized.xlsx")
            self._prepare_workbook(ui_generator, ui_path)
            ui_generator._create_excel_report()
            ui_generator.workbook.close()
            ui_sheet_names, ui_rows = _read_xlsx_rows(ui_path)

            generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
            with (
                mock.patch.object(
                    vuosiraportti_module,
                    "get_latest_tilastointi_pvm_before_date",
                    wraps=vuosiraportti_module.get_latest_tilastointi_pvm_before_date,
                ) as latest_support_date,
                mock.patch.object(
                    vuosiraportti_module,
                    "get_tuen_tiedot_tuen_taso_paatosmaaras",
                    wraps=vuosiraportti_module.get_tuen_tiedot_tuen_taso_paatosmaaras,
                ) as support_aggregates,
                _massahaku_snapshot(settings.READER_DB),
            ):
                report_data = load_vuosiraportti_data(generator)
            self.assertEqual(latest_support_date.call_args.args[-1], settings.READER_DB)
            self.assertEqual(support_aggregates.call_args.args[-1], settings.READER_DB)
            json_data = create_vuosiraportti_json_from_data(report_data, report)
            reader_connection = connections[settings.READER_DB]
            connections_to_check = [reader_connection]
            if settings.READER_DB != DEFAULT_DB_ALIAS:
                connections_to_check.append(connections[DEFAULT_DB_ALIAS])
            captures = [CaptureQueriesContext(connection) for connection in connections_to_check]
            for capture in captures:
                capture.__enter__()
            try:
                self._render(report, report_data, materialized_path)
            finally:
                for capture in reversed(captures):
                    capture.__exit__(None, None, None)
            materialized_sheet_names, materialized_rows = _read_xlsx_rows(materialized_path)

        self.assertEqual(ui_sheet_names, materialized_sheet_names)
        self.assertEqual(ui_sheet_names, ["Varhaiskasvatustiedot"])
        support_json = json_data["sections"]["varhaiskasvatus"]["support"]
        self.assertEqual(support_json["tilastointi_pvm"], support_date.isoformat())
        self.assertEqual(support_json["paatosmaaras"], {"total": 9, "TT01": 2, "TT02": 3, "TT03": 4})
        for label, value in (
            (support_labels[T.EXCEL_TUEN_HALLINTOPAATOKSET], 9),
            (support_labels[T.EXCEL_TUENTASO_TT01], 2),
            (support_labels[T.EXCEL_TUENTASO_TT02], 3),
            (support_labels[T.EXCEL_TUENTASO_TT03], 4),
        ):
            ui_row = next(row for row in ui_rows[ui_sheet_names[0]] if row and row[0] == label)
            materialized_row = next(row for row in materialized_rows[materialized_sheet_names[0]] if row and row[0] == label)
            self.assertEqual(ui_row, materialized_row)
            self.assertEqual(ui_row[1], value)
        date_row = next(
            row for row in ui_rows[ui_sheet_names[0]] if row and row[0] == support_labels[T.EXCEL_TILASTOINTIPAIVAMAARA]
        )
        materialized_date_row = next(
            row
            for row in materialized_rows[materialized_sheet_names[0]]
            if row and row[0] == support_labels[T.EXCEL_TILASTOINTIPAIVAMAARA]
        )
        self.assertEqual(date_row, materialized_date_row)
        self.assertTrue(
            all(len(capture) == 0 for capture in captures),
            [query["sql"] for capture in captures for query in capture],
        )

    def test_materialized_rendering_fails_when_translation_is_missing(self):
        self._use_finnish_report_translations()
        report = self._report(ExcelReportSubtype.ALL.value)
        generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
        with _massahaku_snapshot(settings.READER_DB):
            report_data = load_vuosiraportti_data(generator)
        del report_data["translations"][T.EXCEL_LAPSI_PLURAL.value]

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "missing-translation.xlsx")
            with self.assertRaises(KeyError):
                self._render(report, report_data, path)

    def test_nonzero_annual_aggregates_are_verified_independently(self):
        report = self._report(ExcelReportSubtype.ALL.value)
        generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
        with _massahaku_snapshot(settings.READER_DB):
            report_data = load_vuosiraportti_data(generator)

        self.assertEqual(report_data["toimipaikka_data"]["toimipaikka_count"], 1)
        vaka_totals = report_data["vaka_data"][None][None]
        self.assertEqual(vaka_totals["lapsi_count"], 1)
        self.assertEqual(vaka_totals["suhde_count"], 1)
        self.assertEqual(report_data["tyontekija_id_data"]["palvelussuhde_id_array"], [self.annual_palvelussuhde.id])
        self.assertEqual(
            report_data["tyoskentelypaikka_data"]["84724"]["henkilo_count"],
            1,
        )
        self.assertEqual(report_data["fixed_term_data"][0][1], 1)
        self.assertEqual(report_data["fixed_term_data"][1][1], 1)
        self.assertEqual(report_data["fixed_term_data"][-1][1], 1)

    def test_massahaku_loader_rejects_unscoped_annual_report(self):
        report = self._report(ExcelReportSubtype.ALL.value)
        report.organisaatio = None
        generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)

        with self.assertRaisesRegex(ValueError, "require an organization scope"):
            load_vuosiraportti_data(generator)

    def test_materialized_json_metrics_match_actual_excel_cells_without_queries(self):
        self._use_finnish_report_translations()
        report = self._report(ExcelReportSubtype.ALL.value)
        generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
        with _massahaku_snapshot(settings.READER_DB):
            report_data = load_vuosiraportti_data(generator)
        json_data = create_vuosiraportti_json_from_data(report_data, report)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "metrics.xlsx")
            render_generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB, report_data=report_data)
            labels = {
                "toimipaikat": render_generator._get_translation(T.EXCEL_TOIMIPAIKKA_PLURAL),
                "lapset": render_generator._get_translation(T.EXCEL_LAPSI_PLURAL),
                "suhteet": render_generator._get_translation(T.EXCEL_VARHAISKASVATUSSUHDE_PLURAL),
                "tyontekijat": render_generator._get_translation(T.EXCEL_TYONTEKIJA_PLURAL),
                "tehtavanimike": render_generator._get_translation(T.EXCEL_TYONTEKIJA_BY_TEHTAVANIMIKE),
                "fixed_term": render_generator._get_translation(T.EXCEL_FIXED_TERM_EMPLOYMENT),
            }
            reader_connection = connections[settings.READER_DB]
            connections_to_check = [reader_connection]
            if settings.READER_DB != DEFAULT_DB_ALIAS:
                connections_to_check.append(connections[DEFAULT_DB_ALIAS])
            captures = [CaptureQueriesContext(connection) for connection in connections_to_check]
            for capture in captures:
                capture.__enter__()
            try:
                self._prepare_workbook(render_generator, path)
                render_generator._create_excel_report()
                render_generator.workbook.close()
            finally:
                for capture in reversed(captures):
                    capture.__exit__(None, None, None)
            sheet_names, rows = _read_xlsx_rows(path)
            vaka_sheet, henkilosto_sheet = sheet_names

        def metric(sheet, label, column=2):
            row = next(row for row in rows[sheet] if row and row[0] == label)
            return row[column - 1]

        vaka_json = json_data["sections"]["varhaiskasvatus"]
        henkilosto_json = json_data["sections"]["henkilosto"]
        vaka_totals = vaka_json["vaka_data"]["all"]["all_toimintamuodot"]
        self.assertEqual(metric(vaka_sheet, labels["toimipaikat"]), vaka_json["toimipaikka_data"]["toimipaikka_count"])
        self.assertEqual(metric(vaka_sheet, labels["lapset"]), vaka_totals["lapsi_count"])
        self.assertEqual(metric(vaka_sheet, labels["suhteet"]), vaka_totals["suhde_count"])
        self.assertEqual(
            metric(henkilosto_sheet, labels["tyontekijat"]),
            henkilosto_json["tyoskentelypaikka_data"]["all_tehtavanimikkeet"]["henkilo_count"],
        )
        tehtavanimike_label = next(
            item["name"]
            for item in report_data["koodistot"][Koodistot.tehtavanimike_koodit.value]
            if item["code_value"].lower() == "84724"
        )
        tehtavanimike_label = f"{tehtavanimike_label} (84724)"
        tehtavanimike_row = next(row for row in rows[henkilosto_sheet] if row and row[0] == tehtavanimike_label)
        self.assertEqual(tehtavanimike_row[1], henkilosto_json["tyoskentelypaikka_data"]["84724"]["henkilo_count"])
        fixed_term_row = next(row for row in rows[henkilosto_sheet] if row and row[0] == labels["fixed_term"])
        self.assertEqual(
            rows[henkilosto_sheet][rows[henkilosto_sheet].index(fixed_term_row) + 1][1],
            henkilosto_json["fixed_term_data"][0][1],
        )
        self.assertTrue(
            all(len(capture) == 0 for capture in captures),
            [query["sql"] for capture in captures for query in capture],
        )

    def test_historical_extraction_date_changes_real_vaka_aggregate(self):
        initial_history_date = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.timezone.utc)
        deletion_history_date = datetime.datetime(2026, 2, 1, 12, tzinfo=datetime.timezone.utc)
        vaka_suhde = Varhaiskasvatussuhde.objects.get(varhaiskasvatuspaatos__lapsi=self.annual_child)
        vaka_paatos = vaka_suhde.varhaiskasvatuspaatos
        for instance in (self.annual_child, vaka_paatos, vaka_suhde, self.toimipaikka):
            instance.history.filter(id=instance.id).update(history_date=initial_history_date)
        deleted_history = copy(Varhaiskasvatussuhde.history.get(id=vaka_suhde.id))
        deleted_history.pk = None
        deleted_history.history_type = "-"
        deleted_history.history_date = deletion_history_date
        deleted_history.save()

        statistical_date = datetime.date(2026, 12, 31)
        before_extraction = datetime.datetime(2026, 1, 31, 23, tzinfo=datetime.timezone.utc)
        after_extraction = datetime.datetime(2026, 2, 1, 23, tzinfo=datetime.timezone.utc)
        before_ids = get_yearly_report_lapsi_ids(before_extraction, statistical_date, self.organisaatio.id, settings.READER_DB)
        after_ids = get_yearly_report_lapsi_ids(after_extraction, statistical_date, self.organisaatio.id, settings.READER_DB)
        self.assertEqual(before_ids["lapsi_id_array"], [self.annual_child.id])
        self.assertEqual(before_ids["varhaiskasvatussuhde_id_array"], [vaka_suhde.id])
        self.assertIsNone(after_ids["lapsi_id_array"])
        self.assertIsNone(after_ids["varhaiskasvatussuhde_id_array"])

        before_vaka = get_yearly_report_vaka_data(
            before_extraction, before_ids["varhaiskasvatussuhde_id_array"], settings.READER_DB
        )
        self.assertEqual(before_vaka[None][None]["lapsi_count"], 1)
        self.assertEqual(before_vaka[None][None]["suhde_count"], 1)

        report = self._report(ExcelReportSubtype.VARHAISKASVATUS.value)
        report.target_date_secondary = datetime.date(2026, 1, 31)
        with mock.patch.object(
            vuosiraportti_module,
            "get_yearly_report_lapsi_ids",
            wraps=get_yearly_report_lapsi_ids,
        ) as helper:
            generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
            with _massahaku_snapshot(settings.READER_DB):
                before_data = load_vuosiraportti_data(generator)
        self.assertEqual(helper.call_args.args[0], before_extraction)
        self.assertEqual(before_data["vaka_data"][None][None]["lapsi_count"], 1)

    def test_real_postgres_ui_and_materialized_workbooks_have_identical_cells(self):
        self._use_finnish_report_translations()
        with tempfile.TemporaryDirectory() as temp_dir:
            for subtype in (
                ExcelReportSubtype.ALL.value,
                ExcelReportSubtype.VARHAISKASVATUS.value,
                ExcelReportSubtype.HENKILOSTO.value,
            ):
                report = self._report(subtype)
                ui_path = os.path.join(temp_dir, f"{subtype}_ui.xlsx")
                ui_generator = VuosiraporttiReportGenerator(report)
                self._prepare_workbook(ui_generator, ui_path)
                ui_generator._create_excel_report()
                ui_generator.workbook.close()

                mass_generator = VuosiraporttiReportGenerator(report, data_db_alias=settings.READER_DB)
                with _massahaku_snapshot(settings.READER_DB):
                    report_data = load_vuosiraportti_data(mass_generator)
                mass_path = os.path.join(temp_dir, f"{subtype}_mass.xlsx")
                self._render(report, report_data, mass_path)

                ui_sheets, ui_rows = _read_xlsx_rows(ui_path)
                mass_sheets, mass_rows = _read_xlsx_rows(mass_path)
                self.assertEqual((ui_sheets, ui_rows), (mass_sheets, mass_rows), subtype)
                labels = {value for rows in mass_rows.values() for row in rows for value in row[:1] if isinstance(value, str)}
                if subtype in (ExcelReportSubtype.ALL.value, ExcelReportSubtype.VARHAISKASVATUS.value):
                    self.assertIn("Toimipaikat", labels)
                    self.assertIn("Lapset", labels)
                if subtype in (ExcelReportSubtype.ALL.value, ExcelReportSubtype.HENKILOSTO.value):
                    self.assertIn("Työntekijät", labels)
                    self.assertIn("Varhaiskasvatuksen lastenhoitaja (84724)", labels)

    @override_settings(READER_DB=DEFAULT_DB_ALIAS, PRODUCTION_ENV=False, QA_ENV=False, DEV_ENV=False)
    def test_massahaku_task_generates_real_vuosiraportti_artifacts(self):
        self._use_finnish_report_translations()
        user = User.objects.create_user(username="vuosiraportti-massahaku")
        report = Z8_ExcelReport.objects.create(
            user=user,
            organisaatio=self.organisaatio,
            report_type=ExcelReportType.VUOSIRAPORTTI.value,
            report_subtype=ExcelReportSubtype.ALL.value,
            target_date=datetime.date(2026, 12, 31),
            target_date_secondary=datetime.date(2026, 12, 31),
            language=SupportedLanguage.FI.value,
            password=encrypt_string("MassReportPass1"),
            status=ReportStatus.PENDING.value,
        )

        with tempfile.TemporaryDirectory() as temp_dir, override_settings(EXCEL_PATH=f"{temp_dir}/"):
            with (mock.patch("varda.excel_export.base._encrypt_excel_file", return_value=True),):
                create_mass_excel_report_task.run(report.id)

            report.refresh_from_db()
            self.assertEqual(report.status, ReportStatus.FINISHED.value)
            json_data = read_vuosiraportti_json(report)
            self.assertEqual(set(json_data["sections"]), {"varhaiskasvatus", "henkilosto"})
            self.assertTrue(os.path.exists(get_excel_local_file_path(report)))
            sheet_names, rows = _read_xlsx_rows(get_excel_local_file_path(report))
            self.assertEqual(
                sheet_names,
                ["Varhaiskasvatustiedot", "Henkilöstötiedot"],
            )
            self.assertTrue(all(rows[sheet] for sheet in sheet_names))
