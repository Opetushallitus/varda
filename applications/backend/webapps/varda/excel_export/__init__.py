"""
Excel reports. Tasks are kept in this module so that Celery task names (varda.excel_export.*) do not change.
"""

import logging

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS

from varda.custom_celery import custom_shared_task
from varda.enums.reporting import ReportStatus
from varda.excel_export.constants import PUUTTEELLISET_REPORT_TYPES, ExcelReportType
from varda.excel_export.reports import REPORT_GENERATORS
from varda.excel_export.reports.maksutieto_puuttuu import (
    create_maksutieto_puuttuu_lapsi_json_from_data,
    load_maksutieto_puuttuu_lapsi_data,
)
from varda.excel_export.reports.puutteelliset import create_puutteelliset_json_from_data, load_puutteelliset_data
from varda.excel_export.reports.toimipaikat import (
    create_toimipaikat_voimassa_json_from_data,
    load_toimipaikat_voimassa_data,
)
from varda.excel_export.reports.tyontekijatiedot import (
    _massahaku_snapshot,
    create_tyontekijatiedot_json_from_data,
    load_tyontekijatiedot_data,
)
from varda.excel_export.reports.vakatiedot import create_vakatiedot_json_from_data, load_vakatiedot_data
from varda.excel_export.reports.vuosiraportti import (
    create_vuosiraportti_json_from_data,
    load_vuosiraportti_data,
)
from varda.excel_export.storage import (
    store_maksutieto_puuttuu_json,
    store_puutteelliset_json,
    store_toimipaikat_json,
    store_tyontekijatiedot_json,
    store_vakatiedot_json,
    store_vuosiraportti_json,
)
from varda.models import Z8_ExcelReport

logger = logging.getLogger(__name__)


def _get_report_generator(report, **kwargs):
    generator_class = REPORT_GENERATORS.get(report.report_type)
    if not generator_class:
        logger.error(f"Unknown Excel report type {report.report_type} for report {report.id}")
        report.status = ReportStatus.FAILED.value
        report.save(using=DEFAULT_DB_ALIAS)
        return None
    return generator_class(report, **kwargs)


@custom_shared_task(single_instance=True)
def create_excel_report_task(report_id):
    report = Z8_ExcelReport.objects.filter(id=report_id).first()
    if not report or report.status != ReportStatus.PENDING.value:
        logger.error(f"Error starting Excel report creation with id {report_id}")
        return

    if report_generator := _get_report_generator(report):
        report_generator.generate()


def _load_mass_report_data(report, loader, *loader_args):
    report.status = ReportStatus.CREATING.value
    report.save(using=DEFAULT_DB_ALIAS)
    with _massahaku_snapshot(settings.READER_DB):
        report_generator = _get_report_generator(report, data_db_alias=settings.READER_DB)
        report_data = loader(report_generator, *loader_args)
        report_generator.report_data = report_data
    return report_generator, report_data


def _create_mass_tyontekijatiedot_report(report):
    def loader(report_generator):
        return load_tyontekijatiedot_data(report_generator, report_generator._get_palvelussuhde_filter())

    report_generator, report_data = _load_mass_report_data(report, loader)
    store_tyontekijatiedot_json(
        report,
        create_tyontekijatiedot_json_from_data(report_data, report.report_type),
        report_data["henkilo_id_oid_set"],
    )
    return report_generator


def _create_mass_vakatiedot_report(report):
    report_generator, report_data = _load_mass_report_data(report, load_vakatiedot_data)
    store_vakatiedot_json(report, create_vakatiedot_json_from_data(report_data), report_data["henkilo_id_oid_set"])
    return report_generator


def _create_mass_toimipaikat_report(report):
    report_generator, report_data = _load_mass_report_data(report, load_toimipaikat_voimassa_data)
    store_toimipaikat_json(report, create_toimipaikat_voimassa_json_from_data(report_data))
    return report_generator


def _create_mass_maksutieto_report(report):
    report_generator, report_data = _load_mass_report_data(report, load_maksutieto_puuttuu_lapsi_data)
    store_maksutieto_puuttuu_json(
        report,
        create_maksutieto_puuttuu_lapsi_json_from_data(report_data),
        report_data["henkilo_id_oid_set"],
    )
    return report_generator


def _create_mass_vuosiraportti_report(report):
    report_generator, report_data = _load_mass_report_data(report, load_vuosiraportti_data)
    store_vuosiraportti_json(report, create_vuosiraportti_json_from_data(report_data, report))
    return report_generator


def _create_mass_puutteelliset_report(report):
    report_generator, report_data = _load_mass_report_data(report, load_puutteelliset_data)
    store_puutteelliset_json(
        report,
        create_puutteelliset_json_from_data(report_data, report.report_type),
        report_data["henkilo_id_oid_set"],
    )
    return report_generator


@custom_shared_task(single_instance=True)
def create_mass_excel_report_task(report_id):
    report = Z8_ExcelReport.objects.using(DEFAULT_DB_ALIAS).filter(id=report_id).first()
    if not report or report.status != ReportStatus.PENDING.value:
        logger.error(f"Error starting Excel report creation with id {report_id}")
        return

    logger.info(
        "Starting mass Excel report generation: report_id=%s report_type=%s data_db_alias=%s",
        report.id,
        report.report_type,
        settings.READER_DB,
    )
    try:
        mass_report_handlers = {
            ExcelReportType.TYONTEKIJATIEDOT_VOIMASSA.value: _create_mass_tyontekijatiedot_report,
            ExcelReportType.TYONTEKIJATIEDOT_MAARAAIKAISET_VOIMASSA.value: _create_mass_tyontekijatiedot_report,
            ExcelReportType.VAKATIEDOT_VOIMASSA.value: _create_mass_vakatiedot_report,
            ExcelReportType.TOIMIPAIKAT_VOIMASSA.value: _create_mass_toimipaikat_report,
            ExcelReportType.MAKSUTIETO_PUUTTUU_LAPSI.value: _create_mass_maksutieto_report,
            ExcelReportType.VUOSIRAPORTTI.value: _create_mass_vuosiraportti_report,
            **dict.fromkeys(PUUTTEELLISET_REPORT_TYPES, _create_mass_puutteelliset_report),
        }
        handler = mass_report_handlers.get(report.report_type)
        report_generator = handler(report) if handler else _get_report_generator(report, data_db_alias=settings.READER_DB)
        if not report_generator:
            return
        report_generator.generate()
        logger.info(
            "Mass Excel report generation completed: report_id=%s report_type=%s data_db_alias=%s status=%s",
            report.id,
            report.report_type,
            settings.READER_DB,
            report.status,
        )
    except Exception:
        logger.exception("Mass Excel report generation failed for report %s", report.id)
        report.status = ReportStatus.FAILED.value
        report.save(using=DEFAULT_DB_ALIAS)
        raise
