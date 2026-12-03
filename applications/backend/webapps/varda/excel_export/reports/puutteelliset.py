from django.apps import apps
from django.db import DEFAULT_DB_ALIAS
from django.http import Http404

from varda.enums.koodistot import Koodistot
from varda.enums.translation import Translation as T
from varda.excel_export.base import BaseExcelReportGenerator
from varda.excel_export.constants import ExcelReportType
from varda.excel_export.utils import _get_code_translation, _get_dates_for_model_and_id, _get_json_code_translation
from varda.misc import TemporaryObject, decrypt_henkilotunnus
from varda.models import Lapsi, Toimipaikka, Tyontekija

PUUTTEELLISET_TOIMIPAIKKA_HEADERS = (
    T.EXCEL_TOIMIPAIKKA_NIMI,
    T.EXCEL_TOIMIPAIKKA_OID,
    T.EXCEL_TOIMIPAIKKA_ID,
    T.EXCEL_LAHDEJARJESTELMA,
    T.EXCEL_ERROR,
    T.EXCEL_TIETOSISALTO,
    T.EXCEL_OBJECT_ID,
    T.EXCEL_VOIMASSAOLO,
)

PUUTTEELLISET_LAPSI_HEADERS = (
    T.EXCEL_OPPIJANUMERO,
    T.EXCEL_ETUNIMET,
    T.EXCEL_SUKUNIMI,
    T.EXCEL_HETU,
    T.EXCEL_TURVAKIELTO,
    T.EXCEL_LAPSI_ID,
    T.EXCEL_PAOS_KYTKIN,
    T.EXCEL_PAOS_NIMI,
    T.EXCEL_PAOS_OID,
    T.EXCEL_LAHDEJARJESTELMA,
    T.EXCEL_ERROR,
    T.EXCEL_TIETOSISALTO,
    T.EXCEL_OBJECT_ID,
    T.EXCEL_VOIMASSAOLO,
)

PUUTTEELLISET_TYONTEKIJA_HEADERS = (
    T.EXCEL_OPPIJANUMERO,
    T.EXCEL_ETUNIMET,
    T.EXCEL_SUKUNIMI,
    T.EXCEL_HETU,
    T.EXCEL_TURVAKIELTO,
    T.EXCEL_TYONTEKIJA_ID,
    T.EXCEL_LAHDEJARJESTELMA,
    T.EXCEL_TUNNISTE,
    T.EXCEL_ERROR,
    T.EXCEL_TIETOSISALTO,
    T.EXCEL_OBJECT_ID,
    T.EXCEL_VOIMASSAOLO,
)


class PuutteellisetReportGeneratorBase(BaseExcelReportGenerator):
    viewset_class = None
    headers = ()
    error_koodisto = None
    lahdejarjestelma_koodisto = None

    def __init__(self, report, data_db_alias=None):
        super().__init__(report, data_db_alias=data_db_alias or DEFAULT_DB_ALIAS)
        self.report_data = None
        self._boolean_translations = None

    def _get_cached_boolean_translation(self, value):
        if self._boolean_translations is None:
            self._boolean_translations = {
                True: self._get_translation(T.EXCEL_YES),
                False: self._get_translation(T.EXCEL_NO),
            }
        return self._boolean_translations[bool(value)]

    def _get_instance_values(self, instance_data, entity=None):
        raise NotImplementedError

    def _create_excel_report(self):
        if self.report_data is not None:
            self._create_excel_report_from_data(self.report_data)
            return

        viewset = self.viewset_class()

        worksheet = self._add_worksheet(T.EXCEL_PUUTTEELLISET_TIEDOT)
        self._write_headers(worksheet, self.headers)

        # Initialize ViewSet by setting properties
        viewset.vakajarjestaja_id = self.organisaatio_id
        viewset.vakajarjestaja_oid = self.report.organisaatio.organisaatio_oid
        viewset.format_kwarg = None
        temp_request_object = TemporaryObject()
        temp_request_object.user = self.report.user
        temp_request_object.query_params = {}
        viewset.request = temp_request_object

        try:
            # Verify permissions and set internal properties
            viewset.verify_permissions()
        except Http404:
            # No permissions
            return None

        self.error_koodisto = self._get_koodisto_with_translations(Koodistot.virhe_koodit.value)
        self.lahdejarjestelma_koodisto = self._get_koodisto_with_translations(Koodistot.lahdejarjestelma_koodit.value)

        queryset = viewset.get_queryset()
        serializer_data = viewset.get_serializer(queryset, many=True).data

        index = 1
        for instance_data in serializer_data:
            instance_values = self._get_instance_values(instance_data)
            for error in instance_data["errors"]:
                for model_id in error["model_id_list"]:
                    error_values = [
                        _get_code_translation(self.error_koodisto, error["error_code"]),
                        error["model_name"],
                        model_id,
                        _get_dates_for_model_and_id(error["model_name"], model_id),
                    ]
                    self._write_row(worksheet, index, instance_values + error_values)
                    index += 1

    def _create_excel_report_from_data(self, report_data):
        worksheet = self._add_worksheet(T.EXCEL_PUUTTEELLISET_TIEDOT)
        self._write_headers(worksheet, self.headers)
        for index, row in enumerate(report_data["excel_rows"], 1):
            self._write_row(worksheet, index, row)


class PuutteellisetToimipaikkaReportGenerator(PuutteellisetReportGeneratorBase):
    filename_key = T.EXCEL_FILENAME_PUUTTEELLISET_TOIMIPAIKKA
    headers = PUUTTEELLISET_TOIMIPAIKKA_HEADERS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from varda.viewsets_reporting import ErrorReportToimipaikatViewSet  # Import locally to avoid circular reference

        self.viewset_class = ErrorReportToimipaikatViewSet

    def _get_instance_values(self, instance_data, entity=None):
        toimipaikka = entity or Toimipaikka.objects.using(self.data_db_alias).get(id=instance_data["toimipaikka_id"])
        self.lahdejarjestelma_koodisto = self.lahdejarjestelma_koodisto or self._get_koodisto_with_translations(
            Koodistot.lahdejarjestelma_koodit.value
        )
        return [
            toimipaikka.nimi,
            toimipaikka.organisaatio_oid,
            toimipaikka.id,
            _get_code_translation(self.lahdejarjestelma_koodisto, toimipaikka.lahdejarjestelma),
        ]


class PuutteellisetLapsiReportGenerator(PuutteellisetReportGeneratorBase):
    filename_key = T.EXCEL_FILENAME_PUUTTEELLISET_LAPSI
    headers = PUUTTEELLISET_LAPSI_HEADERS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from varda.viewsets_reporting import ErrorReportLapsetViewSet  # Import locally to avoid circular reference

        self.viewset_class = ErrorReportLapsetViewSet

    def _get_instance_values(self, instance_data, entity=None):
        lapsi = entity or Lapsi.objects.using(self.data_db_alias).select_related(
            "henkilo", "paos_organisaatio", "oma_organisaatio"
        ).get(id=instance_data["lapsi_id"])
        henkilo = lapsi.henkilo
        hetu = (
            instance_data["hetu"]
            if "hetu" in instance_data
            else decrypt_henkilotunnus(henkilo.henkilotunnus, henkilo_id=henkilo.id, raise_error=False)
        )
        values = [
            henkilo.henkilo_oid,
            henkilo.etunimet,
            henkilo.sukunimi,
            hetu,
            self._get_cached_boolean_translation(henkilo.turvakielto),
            lapsi.id,
            self._get_cached_boolean_translation(lapsi.paos_kytkin),
        ]

        if lapsi.paos_kytkin:
            paos_organisaatio = (
                lapsi.paos_organisaatio if self.organisaatio_id != lapsi.paos_organisaatio_id else lapsi.oma_organisaatio
            )
            values.extend([paos_organisaatio.nimi, paos_organisaatio.organisaatio_oid])
        else:
            values.extend([None, None])

        self.lahdejarjestelma_koodisto = self.lahdejarjestelma_koodisto or self._get_koodisto_with_translations(
            Koodistot.lahdejarjestelma_koodit.value
        )
        values.append(_get_code_translation(self.lahdejarjestelma_koodisto, lapsi.lahdejarjestelma))
        return values


class PuutteellisetTyontekijaReportGenerator(PuutteellisetReportGeneratorBase):
    filename_key = T.EXCEL_FILENAME_PUUTTEELLISET_TYONTEKIJA
    headers = PUUTTEELLISET_TYONTEKIJA_HEADERS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from varda.viewsets_reporting import ErrorReportTyontekijatViewSet  # Import locally to avoid circular reference

        self.viewset_class = ErrorReportTyontekijatViewSet

    def _get_instance_values(self, instance_data, entity=None):
        tyontekija = entity or Tyontekija.objects.using(self.data_db_alias).select_related("henkilo").get(
            id=instance_data["tyontekija_id"]
        )
        henkilo = tyontekija.henkilo
        hetu = (
            instance_data["hetu"]
            if "hetu" in instance_data
            else decrypt_henkilotunnus(henkilo.henkilotunnus, henkilo_id=henkilo.id, raise_error=False)
        )
        self.lahdejarjestelma_koodisto = self.lahdejarjestelma_koodisto or self._get_koodisto_with_translations(
            Koodistot.lahdejarjestelma_koodit.value
        )
        return [
            henkilo.henkilo_oid,
            henkilo.etunimet,
            henkilo.sukunimi,
            hetu,
            self._get_cached_boolean_translation(henkilo.turvakielto),
            tyontekija.id,
            _get_code_translation(self.lahdejarjestelma_koodisto, tyontekija.lahdejarjestelma),
            tyontekija.tunniste,
        ]


def _format_error_dates(instance):
    if instance is None or not hasattr(instance, "alkamis_pvm") or not hasattr(instance, "paattymis_pvm"):
        return None
    alkamis_pvm = instance.alkamis_pvm.strftime("%d.%m.%Y") if instance.alkamis_pvm else ""
    paattymis_pvm = instance.paattymis_pvm.strftime("%d.%m.%Y") if instance.paattymis_pvm else ""
    return f"{alkamis_pvm}-{paattymis_pvm}"


def _load_error_dates(data_db_alias, serializer_data):
    ids_by_model = {}
    for instance_data in serializer_data:
        for error in instance_data["errors"]:
            ids_by_model.setdefault(error["model_name"], set()).update(error["model_id_list"])

    dates = {}
    for model_name, model_ids in ids_by_model.items():
        model = apps.get_app_config("varda").get_model(model_name)
        queryset = model.objects.using(data_db_alias).filter(id__in=model_ids)
        for instance in queryset:
            dates[(model_name, instance.id)] = _format_error_dates(instance)
    return dates


def load_puutteelliset_data(generator):
    viewset = generator.viewset_class()
    viewset.vakajarjestaja_id = generator.organisaatio_id
    viewset.vakajarjestaja_oid = generator.report.organisaatio.organisaatio_oid
    # RAPORTTIEN_KATSELIJA grants organization-scoped access to all reporting domains.
    viewset.is_vakatiedot_permissions = True
    viewset.is_tyontekijatiedot_permissions = True
    viewset.is_huoltajatiedot_permissions = True
    viewset.format_kwarg = None
    temp_request_object = TemporaryObject()
    temp_request_object.user = generator.report.user
    temp_request_object.query_params = {}
    viewset.request = temp_request_object
    generator.error_koodisto = generator._get_koodisto_with_translations(Koodistot.virhe_koodit.value)
    generator.lahdejarjestelma_koodisto = generator._get_koodisto_with_translations(Koodistot.lahdejarjestelma_koodit.value)
    queryset = list(viewset.get_queryset())
    if isinstance(generator, PuutteellisetToimipaikkaReportGenerator):
        entity_key = "toimipaikka_id"
        entities = {instance.id: instance for instance in queryset}
    elif isinstance(generator, PuutteellisetLapsiReportGenerator):
        entity_key = "lapsi_id"
        entities = (
            Lapsi.objects.using(generator.data_db_alias)
            .select_related("henkilo", "paos_organisaatio", "oma_organisaatio")
            .in_bulk([instance.id for instance in queryset])
        )
    else:
        entity_key = "tyontekija_id"
        entities = (
            Tyontekija.objects.using(generator.data_db_alias)
            .select_related("henkilo")
            .in_bulk([instance.id for instance in queryset])
        )
    if not isinstance(generator, PuutteellisetToimipaikkaReportGenerator):
        for instance in queryset:
            entity = entities[instance.id]
            instance._state.fields_cache.update(entity._state.fields_cache)
    serializer_data = viewset.get_serializer(queryset, many=True).data
    error_dates = _load_error_dates(generator.data_db_alias, serializer_data)
    entries = []
    excel_rows = []
    henkilo_id_oid_set = set()
    for instance_data in serializer_data:
        instance_data = dict(instance_data)
        entity = entities[instance_data[entity_key]]
        if isinstance(generator, PuutteellisetToimipaikkaReportGenerator):
            instance_data["lahdejarjestelma"] = _get_json_code_translation(
                generator.lahdejarjestelma_koodisto, entity.lahdejarjestelma
            )
        elif isinstance(generator, PuutteellisetLapsiReportGenerator):
            henkilo_id_oid_set.add((entity.henkilo_id, entity.henkilo.henkilo_oid))
            instance_data.update(
                hetu=decrypt_henkilotunnus(entity.henkilo.henkilotunnus, henkilo_id=entity.henkilo_id, raise_error=False),
                turvakielto=bool(entity.henkilo.turvakielto),
                paos_kytkin=bool(entity.paos_kytkin),
                lahdejarjestelma=_get_json_code_translation(generator.lahdejarjestelma_koodisto, entity.lahdejarjestelma),
            )
        else:
            henkilo_id_oid_set.add((entity.henkilo_id, entity.henkilo.henkilo_oid))
            instance_data.update(
                hetu=decrypt_henkilotunnus(entity.henkilo.henkilotunnus, henkilo_id=entity.henkilo_id, raise_error=False),
                turvakielto=bool(entity.henkilo.turvakielto),
                lahdejarjestelma=_get_json_code_translation(generator.lahdejarjestelma_koodisto, entity.lahdejarjestelma),
            )

        puutteet = []
        excel_instance_values = generator._get_instance_values(instance_data, entity=entity)
        for error in instance_data["errors"]:
            for model_id in error["model_id_list"]:
                puute = {
                    "error_code": error["error_code"],
                    "description": error["description"],
                    "model_name": error["model_name"],
                    "model_id": model_id,
                    "voimassaolo": error_dates.get((error["model_name"], model_id)),
                }
                puutteet.append(puute)
                excel_rows.append(
                    excel_instance_values
                    + [
                        _get_code_translation(generator.error_koodisto, error["error_code"]),
                        error["model_name"],
                        model_id,
                        puute["voimassaolo"],
                    ]
                )
        instance_data["puutteet"] = puutteet
        entries.append(instance_data)
    return {"entries": entries, "excel_rows": excel_rows, "henkilo_id_oid_set": henkilo_id_oid_set}


def create_puutteelliset_json_from_data(report_data, report_type):
    entries = []
    for instance_data in report_data["entries"]:
        if report_type == ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value:
            entry = {
                "toimipaikka_id": instance_data["toimipaikka_id"],
                "nimi": instance_data["nimi"],
                "oid": instance_data["organisaatio_oid"],
                "lahdejarjestelma": instance_data["lahdejarjestelma"],
                "puutteet": instance_data["puutteet"],
            }
        elif report_type == ExcelReportType.PUUTTEELLISET_LAPSI.value:
            entry = {
                key: instance_data[key]
                for key in (
                    "lapsi_id",
                    "henkilo_id",
                    "henkilo_oid",
                    "etunimet",
                    "sukunimi",
                    "hetu",
                    "turvakielto",
                    "lahdejarjestelma",
                    "paos_kytkin",
                    "oma_organisaatio_id",
                    "oma_organisaatio_oid",
                    "oma_organisaatio_nimi",
                    "paos_organisaatio_id",
                    "paos_organisaatio_oid",
                    "paos_organisaatio_nimi",
                )
            }
            entry["puutteet"] = instance_data["puutteet"]
        else:
            entry = {
                key: instance_data[key]
                for key in (
                    "tyontekija_id",
                    "henkilo_id",
                    "henkilo_oid",
                    "etunimet",
                    "sukunimi",
                    "hetu",
                    "turvakielto",
                    "lahdejarjestelma",
                )
            }
            entry["puutteet"] = instance_data["puutteet"]
        entries.append(entry)
    key = {
        ExcelReportType.PUUTTEELLISET_TOIMIPAIKKA.value: "puutteelliset_toimipaikat",
        ExcelReportType.PUUTTEELLISET_LAPSI.value: "puutteelliset_lapset",
        ExcelReportType.PUUTTEELLISET_TYONTEKIJA.value: "puutteelliset_tyontekijat",
    }[report_type]
    return {"raportti": report_type, "schema_version": 1, key: entries}
