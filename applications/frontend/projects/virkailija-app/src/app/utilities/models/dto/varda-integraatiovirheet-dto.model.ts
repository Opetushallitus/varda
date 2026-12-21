export interface IntegraatiovirheDTO {
  request_method: string;
  request_url_simple: string;
  error_code: string;
  kentta: string | null;
  response_code: number;
  count: number;
  first_timestamp: string;
  last_timestamp: string;
  http_status_kuvaus: string;
  kuvaus?: string;
}

export interface IntegraatiovirheOrganisaatioDTO {
  vakajarjestaja_id: number;
  vakajarjestaja_nimi: string;
  vakajarjestaja_oid: string;
  failed_count: number;
  lahdejarjestelmat: Array<string>;
  virheet_laskettu_pyynnoista: number;
  virheet: Array<IntegraatiovirheDTO>;
}

export interface IntegraatiovirheetReportDTO {
  summary_date_after: string;
  summary_date_before: string;
  organisaatiot: Array<IntegraatiovirheOrganisaatioDTO>;
}
