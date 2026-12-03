import { Component } from '@angular/core';
import { MatTableDataSource, MatTable, MatColumnDef, MatHeaderCellDef, MatHeaderCell, MatCellDef, MatCell, MatHeaderRowDef, MatHeaderRow, MatRowDef, MatRow } from '@angular/material/table';
import { ActivatedRoute } from '@angular/router';
import { TranslateService, TranslatePipe } from '@ngx-translate/core';
import { AuthService } from 'projects/virkailija-app/src/app/core/auth/auth.service';
import { VardaRaportitService } from 'projects/virkailija-app/src/app/core/services/varda-raportit.service';
import { VardaVakajarjestajaService } from 'projects/virkailija-app/src/app/core/services/varda-vakajarjestaja.service';
import { VardaTiedonsiirtoYhteenvetoDTO } from 'projects/virkailija-app/src/app/utilities/models/dto/varda-tiedonsiirto-dto.model';
import { AbstractTiedonsiirrotSectionsComponent } from '../tiedonsiirrot-sections.abstract';
import { DateTime } from 'luxon';
import { FormControl, FormGroup, FormsModule, ReactiveFormsModule } from '@angular/forms';
import { TiedonsiirtoFilterComponent } from '../tiedonsiirto-filter/tiedonsiirto-filter.component';
import { TiedonsiirtoFilterHeaderComponent } from '../tiedonsiirto-filter-header/tiedonsiirto-filter-header.component';
import { VardaDatepickerComponent } from '../../../../../shared/components/varda-datepicker/varda-datepicker.component';
import { MatProgressBar } from '@angular/material/progress-bar';
import { VardaErrorFieldComponent } from '../../../../../shared/components/varda-error-field/varda-error-field.component';
import { MatPaginator } from '@angular/material/paginator';
import { MarkdownTranslatePipe } from 'varda-shared';


@Component({
    selector: 'app-varda-tiedonsiirrot-yhteenveto',
    templateUrl: './tiedonsiirrot-yhteenveto.component.html',
    styleUrls: [
        './tiedonsiirrot-yhteenveto.component.css',
        '../varda-tiedonsiirrot.component.css',
        '../../varda-raportit.component.css'
    ],
    imports: [
        TiedonsiirtoFilterComponent,
        MatTable,
        MatColumnDef,
        MatHeaderCellDef,
        MatHeaderCell,
        TiedonsiirtoFilterHeaderComponent,
        FormsModule,
        ReactiveFormsModule,
        VardaDatepickerComponent,
        MatCellDef,
        MatCell,
        MatHeaderRowDef,
        MatHeaderRow,
        MatRowDef,
        MatRow,
        MatProgressBar,
        VardaErrorFieldComponent,
        MatPaginator,
        TranslatePipe,
        MarkdownTranslatePipe
    ]
})
export class VardaTiedonsiirrotYhteenvetoComponent extends AbstractTiedonsiirrotSectionsComponent {
  yhteenvedot: MatTableDataSource<VardaTiedonsiirtoYhteenvetoDTO>;


  columnFields = [
    { key: 'date', name: this.i18n.tiedonsiirrot_yhteenveto_date },
    { key: 'successful', name: this.i18n.tiedonsiirrot_yhteenveto_successful },
    { key: 'unsuccessful', name: this.i18n.tiedonsiirrot_yhteenveto_unsuccessful },
    { key: 'total', name: this.i18n.tiedonsiirrot_yhteenveto_unsuccessful },
    { key: 'username', name: this.i18n.tiedonsiirrot_kayttaja },
  ];

  constructor(
    protected authService: AuthService,
    protected translateService: TranslateService,
    protected route: ActivatedRoute,
    protected vakajarjestajaService: VardaVakajarjestajaService,
    protected raportitService: VardaRaportitService,
  ) {
    super(authService, translateService, route, vakajarjestajaService, raportitService);

    this.resetTimestampFormGroup();
  }

  getPage(firstPage?: boolean) {
    if (!this.validateFilters()) {
      // Filters are not valid
      return;
    }

    this.yhteenvedot = null;
    this.isLoading = true;

    if (firstPage) {
      this.searchFilter.cursor = null;
      this.searchFilter.reverse = false;
    }

    this.raportitService.getTiedonsiirrotYhteenveto(this.getSearchFilter()).subscribe({
      next: yhteenvetoData => {
        this.parseCursors(yhteenvetoData);
        this.yhteenvedot = new MatTableDataSource(yhteenvetoData.results);
      },
      error: (err) => this.errorService.handleError(err)
    }).add(() => setTimeout(() => this.isLoading = false, 500));
  }

  resetTimestampFormGroup() {
    this.timestampFormGroup = new FormGroup({
      timestampAfter: new FormControl(DateTime.now().minus({ days: 6 })),
      timestampBefore: new FormControl(DateTime.now())
    });
    this.timestampAfterChange(this.timestampFormGroup.controls.timestampAfter.value);
  }
}
