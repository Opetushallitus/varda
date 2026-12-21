import { Component, ElementRef, Input, OnChanges, ViewChild } from '@angular/core';
import { TyontekijaKooste } from '../../../../utilities/models/dto/varda-henkilohaku-dto.model';
import { VardaApiService } from '../../../../core/services/varda-api.service';
import { KoodistoEnum, VardaDateService, KoodistoValueDirective } from 'varda-shared';
import { UserAccess } from '../../../../utilities/models/varda-user-access.model';
import { VardaResultAbstractComponent } from '../varda-result-abstract.component';
import { VardaKoosteApiService } from 'projects/virkailija-app/src/app/core/services/varda-kooste-api.service';
import { MatCard, MatCardHeader, MatCardTitle, MatCardContent } from '@angular/material/card';
import { VardaTimestampComponent } from '../../varda-henkilo-form/varda-timestamp/varda-timestamp.component';
import { MatIcon } from '@angular/material/icon';
import { MatTable, MatColumnDef, MatHeaderCellDef, MatHeaderCell, MatCellDef, MatCell, MatHeaderRowDef, MatHeaderRow, MatRowDef, MatRow } from '@angular/material/table';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle } from '@angular/material/expansion';
import { VardaShowMoreLessComponent } from '../../../../shared/components/varda-show-more-less/varda-show-more-less.component';
import { SlicePipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-varda-result-tyontekija',
    templateUrl: './varda-result-tyontekija.component.html',
    styleUrls: ['./varda-result-tyontekija.component.css'],
    imports: [
        MatCard,
        MatCardHeader,
        MatCardTitle,
        VardaTimestampComponent,
        MatCardContent,
        MatIcon,
        MatTable,
        MatColumnDef,
        MatHeaderCellDef,
        MatHeaderCell,
        MatCellDef,
        MatCell,
        KoodistoValueDirective,
        MatHeaderRowDef,
        MatHeaderRow,
        MatRowDef,
        MatRow,
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        VardaShowMoreLessComponent,
        SlicePipe,
        TranslatePipe
    ]
})
export class VardaResultTyontekijaComponent extends VardaResultAbstractComponent implements OnChanges {
  @Input() tyontekijaId: number;
  @Input() userAccess: UserAccess;
  @ViewChild('scrollTo') scrollTo: ElementRef<HTMLElement>;

  koodistoEnum = KoodistoEnum;
  tyontekijaKooste: TyontekijaKooste = null;

  constructor(
    private koosteService: VardaKoosteApiService,
    private vardaApiService: VardaApiService,
    dateService: VardaDateService,
  ) {
    super(dateService);
  }

  ngOnChanges() {
    this.fetchTyontekija(this.tyontekijaId);
  }

  fetchTyontekija(id: number) {
    this.koosteService.getTyontekijaKooste(id).subscribe(data => {
      this.tyontekijaKooste = data;
      this.scrollTo.nativeElement.scrollIntoView({behavior: 'smooth', block: 'start'});
    });
  }
}
