import { Component, OnDestroy, OnInit } from '@angular/core';
import { VirkailijaTranslations } from '../../../../../../assets/i18n/virkailija-translations.enum';
import { BehaviorSubject, Observable, Subscription } from 'rxjs';
import { ErrorTree, VardaErrorMessageService } from '../../../../../core/services/varda-error-message.service';
import { KoodistoEnum, VardaKoodistoService, VardaDateService, KoodistoPipe, VardaDateMinutes, MarkdownTranslatePipe } from 'varda-shared';
import { DateTime } from 'luxon';
import { VardaRaportitService } from '../../../../../core/services/varda-raportit.service';
import { TranslateService, TranslatePipe } from '@ngx-translate/core';
import { FormsModule } from '@angular/forms';
import { VardaDatepickerComponent } from '../../../../../shared/components/varda-datepicker/varda-datepicker.component';
import { MatIcon } from '@angular/material/icon';
import { MatTable, MatColumnDef, MatHeaderCellDef, MatHeaderCell, MatCellDef, MatCell, MatHeaderRowDef, MatHeaderRow, MatRowDef, MatRow } from '@angular/material/table';
import { MatProgressBar } from '@angular/material/progress-bar';
import { MatTooltip } from '@angular/material/tooltip';
import { VardaErrorFieldComponent } from '../../../../../shared/components/varda-error-field/varda-error-field.component';
import { AsyncPipe } from '@angular/common';
import { IntegraatiovirheetReportDTO, IntegraatiovirheOrganisaatioDTO } from '../../../../../utilities/models/dto/varda-integraatiovirheet-dto.model';

@Component({
    selector: 'app-varda-integraatiovirheet',
    templateUrl: './varda-integraatiovirheet.component.html',
    styleUrls: ['./varda-integraatiovirheet.component.css'],
    imports: [
        FormsModule,
        VardaDatepickerComponent,
        MatIcon,
        MatTable,
        MatColumnDef,
        MatHeaderCellDef,
        MatHeaderCell,
        MatCellDef,
        MatCell,
        MatHeaderRowDef,
        MatHeaderRow,
        MatRowDef,
        MatRow,
        MatProgressBar,
        MatTooltip,
        VardaErrorFieldComponent,
        AsyncPipe,
        TranslatePipe,
        KoodistoPipe,
        VardaDateMinutes,
        MarkdownTranslatePipe
    ]
})
export class VardaIntegraatiovirheetComponent implements OnInit, OnDestroy {
  i18n = VirkailijaTranslations;
  isLoading = new BehaviorSubject<boolean>(true);
  errors: Observable<Array<ErrorTree>>;
  displayedColumns = ['organisaatio', 'lahdejarjestelmat', 'failedCount'];
  displayedHiddenColumns = ['requestMethod', 'endpoint', 'errorCode', 'kentta', 'count', 'first', 'last'];
  koodistoEnum = KoodistoEnum;

  subscriptions: Array<Subscription> = [];

  searchFilter: { summary_date_after: DateTime; summary_date_before: DateTime } = {
    summary_date_after: DateTime.now().minus({ days: 29 }),
    summary_date_before: DateTime.now()
  };
  report: IntegraatiovirheetReportDTO = null;
  expandedInstance: IntegraatiovirheOrganisaatioDTO = null;

  private errorService: VardaErrorMessageService;

  constructor(
    private raportitService: VardaRaportitService,
    private translateService: TranslateService,
    private dateService: VardaDateService,
    private koodistoService: VardaKoodistoService
  ) {
    this.errorService = new VardaErrorMessageService(this.translateService);
    this.errors = this.errorService.initErrorList();
  }

  ngOnInit(): void {
    this.getIntegraatiovirheet();
  }

  ngOnDestroy(): void {
    this.subscriptions.forEach(sub => sub.unsubscribe());
  }

  getIntegraatiovirheet() {
    this.isLoading.next(true);
    this.errorService.resetErrorList();
    this.report = null;
    this.expandedInstance = null;
    this.subscriptions.forEach(sub => sub.unsubscribe());
    this.subscriptions = [];

    const parsedFilter: Record<string, unknown> = {};

    if (this.searchFilter.summary_date_after && this.searchFilter.summary_date_after.isValid) {
      parsedFilter.summary_date_after = this.dateService.luxonToVardaDate(this.searchFilter.summary_date_after);
    }

    if (this.searchFilter.summary_date_before && this.searchFilter.summary_date_before.isValid) {
      parsedFilter.summary_date_before = this.dateService.luxonToVardaDate(this.searchFilter.summary_date_before);
    }

    this.raportitService.getRequestSummaryIntegraatiovirheet(parsedFilter).subscribe({
      next: data => {
        this.report = data;
        for (const organisaatio of data.organisaatiot ?? []) {
          for (const virhe of organisaatio.virheet ?? []) {
            if (virhe.error_code?.startsWith('HTTP ')) {
              virhe.kuvaus = virhe.http_status_kuvaus;
            } else {
              this.subscriptions.push(
                this.koodistoService.getCodeValueFromKoodisto(KoodistoEnum.virhe, virhe.error_code).subscribe(code => {
                  virhe.kuvaus = code?.name || virhe.http_status_kuvaus;
                })
              );
            }
          }
        }
      },
      error: (err) => this.errorService.handleError(err)
    }).add(() => this.isLoading.next(false));
  }
}
