from django.db import DEFAULT_DB_ALIAS
from django.db.models import Count, Exists, OuterRef, Q

from varda.enums.translation import Translation as T
from varda.excel_export.base import BaseExcelReportGenerator
from varda.excel_export.constants import ExcelReportType
from varda.misc import decrypt_henkilotunnus
from varda.models import Lapsi, Maksutieto, Varhaiskasvatuspaatos

MAKSUTIETO_PUUTTUU_LAPSI_HEADERS = (
    T.EXCEL_VAKATOIMIJA_NIMI,
    T.EXCEL_OPPIJANUMERO,
    T.EXCEL_ETUNIMET,
    T.EXCEL_SUKUNIMI,
    T.EXCEL_HETU,
    T.EXCEL_LAPSI_ID,
    T.EXCEL_HUOLTAJUUSSUHTEET_VOIMASSA,
)


class MaksutietoPuuttuuLapsiReportGenerator(BaseExcelReportGenerator):
    filename_key = T.EXCEL_FILENAME_MAKSUTIETO_PUUTTUU_LAPSI

    def __init__(self, report, data_db_alias=DEFAULT_DB_ALIAS, report_data=None):
        super().__init__(report, data_db_alias=data_db_alias)
        self.report_data = report_data

    def _get_lapset_queryset(self):
        target_date = self.report.target_date

        overlapping_maksutieto_subquery = (
            Maksutieto.objects.using(self.data_db_alias)
            .filter(huoltajuussuhteet__lapsi=OuterRef("id"), alkamis_pvm__lte=target_date)
            .filter(Q(paattymis_pvm__gte=target_date) | Q(paattymis_pvm__isnull=True))
        )
        active_vakasuhde_subquery = (
            Varhaiskasvatuspaatos.objects.using(self.data_db_alias)
            .filter(lapsi=OuterRef("id"), alkamis_pvm__lte=target_date)
            .filter(
                Q(paattymis_pvm__gte=target_date) | Q(paattymis_pvm__isnull=True),
                varhaiskasvatussuhteet__alkamis_pvm__lte=target_date,
            )
            .filter(
                Q(varhaiskasvatussuhteet__paattymis_pvm__gte=target_date) | Q(varhaiskasvatussuhteet__paattymis_pvm__isnull=True)
            )
        )
        return (
            Lapsi.objects.using(self.data_db_alias)
            .annotate(
                has_maksutieto_overlap=Exists(overlapping_maksutieto_subquery),
                has_active_vakasuhde=Exists(active_vakasuhde_subquery),
                active_huoltajuussuhteet_count=Count("huoltajuussuhteet", filter=Q(huoltajuussuhteet__voimassa_kytkin=True)),
            )
            .filter(
                has_maksutieto_overlap=False,
                has_active_vakasuhde=True,
                **({"vakatoimija": self.report.organisaatio} if self.report.organisaatio else {}),
            )
            .values(
                "henkilo__id",
                "henkilo__henkilo_oid",
                "henkilo__etunimet",
                "henkilo__sukunimi",
                "henkilo__henkilotunnus",
                "id",
                "active_huoltajuussuhteet_count",
                "vakatoimija__nimi",
            )
            .distinct()
            .order_by("vakatoimija__nimi", "henkilo__henkilo_oid")
        )

    def _create_excel_report(self):
        if self.report_data is not None:
            self._create_excel_report_from_data(self.report_data)
            return

        maksutieto_puuttuu_sheet = self._add_worksheet(T.EXCEL_MAKSUTIETO_PUUTTUU_LAPSI)
        self._write_headers(maksutieto_puuttuu_sheet, MAKSUTIETO_PUUTTUU_LAPSI_HEADERS)
        for index, lapsi in enumerate(self._get_lapset_queryset().iterator(chunk_size=500), 1):
            lapsi_values = [
                lapsi["vakatoimija__nimi"],
                lapsi["henkilo__henkilo_oid"],
                lapsi["henkilo__etunimet"],
                lapsi["henkilo__sukunimi"],
                decrypt_henkilotunnus(lapsi["henkilo__henkilotunnus"], henkilo_id=lapsi["henkilo__id"], raise_error=False),
                lapsi["id"],
                lapsi["active_huoltajuussuhteet_count"],
            ]
            self._write_row(maksutieto_puuttuu_sheet, index, lapsi_values)

    def _create_excel_report_from_data(self, report_data):
        maksutieto_puuttuu_sheet = self._add_worksheet(T.EXCEL_MAKSUTIETO_PUUTTUU_LAPSI)
        self._write_headers(maksutieto_puuttuu_sheet, MAKSUTIETO_PUUTTUU_LAPSI_HEADERS)
        for index, lapsi in enumerate(report_data["lapset"], 1):
            lapsi_values = [
                lapsi["vakatoimija_nimi"],
                lapsi["oppijanumero"],
                lapsi["etunimet"],
                lapsi["sukunimi"],
                lapsi["hetu"],
                lapsi["lapsi_id"],
                lapsi["voimassa_olevien_huoltajuussuhteiden_maara"],
            ]
            self._write_row(maksutieto_puuttuu_sheet, index, lapsi_values)


def load_maksutieto_puuttuu_lapsi_data(generator):
    lapset = []
    henkilo_id_oid_set = set()
    for lapsi in generator._get_lapset_queryset().iterator(chunk_size=500):
        henkilo_id_oid_set.add((lapsi["henkilo__id"], lapsi["henkilo__henkilo_oid"]))
        lapsi_data = {
            "vakatoimija_nimi": lapsi["vakatoimija__nimi"],
            "oppijanumero": lapsi["henkilo__henkilo_oid"],
            "etunimet": lapsi["henkilo__etunimet"],
            "sukunimi": lapsi["henkilo__sukunimi"],
            "hetu": decrypt_henkilotunnus(lapsi["henkilo__henkilotunnus"], henkilo_id=lapsi["henkilo__id"], raise_error=False),
            "lapsi_id": lapsi["id"],
            "voimassa_olevien_huoltajuussuhteiden_maara": lapsi["active_huoltajuussuhteet_count"],
        }
        lapset.append(lapsi_data)
    return {"lapset": lapset, "henkilo_id_oid_set": henkilo_id_oid_set}


def create_maksutieto_puuttuu_lapsi_json_from_data(report_data):
    return {
        "raportti": ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value,
        "schema_version": 1,
        "lapset": report_data["lapset"],
    }
