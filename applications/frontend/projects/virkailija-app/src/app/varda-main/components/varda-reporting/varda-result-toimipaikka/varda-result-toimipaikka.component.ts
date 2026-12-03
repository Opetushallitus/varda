import { Component, ElementRef, Input, OnChanges, ViewChild } from '@angular/core';
import { VardaKoosteApiService } from 'projects/virkailija-app/src/app/core/services/varda-kooste-api.service';
import { KoodistoEnum, VardaDateService, KoodistoValueDirective } from 'varda-shared';
import { ToimipaikkaKooste } from '../../../../utilities/models/dto/varda-toimipaikka-dto.model';
import { VardaResultAbstractComponent } from '../varda-result-abstract.component';
import { MatCard, MatCardHeader, MatCardTitle, MatCardSubtitle, MatCardContent } from '@angular/material/card';
import { VardaTimestampComponent } from '../../varda-henkilo-form/varda-timestamp/varda-timestamp.component';
import { VardaShowMoreLessComponent } from '../../../../shared/components/varda-show-more-less/varda-show-more-less.component';
import { SlicePipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-varda-result-toimipaikka',
    templateUrl: './varda-result-toimipaikka.component.html',
    styleUrls: ['./varda-result-toimipaikka.component.css'],
    imports: [
        MatCard,
        MatCardHeader,
        MatCardTitle,
        VardaTimestampComponent,
        MatCardSubtitle,
        MatCardContent,
        KoodistoValueDirective,
        VardaShowMoreLessComponent,
        SlicePipe,
        TranslatePipe
    ]
})
export class VardaResultToimipaikkaComponent extends VardaResultAbstractComponent implements OnChanges {
  @Input() toimipaikkaId: number;
  @ViewChild('scrollTo') scrollTo: ElementRef<HTMLElement>;

  koodistoEnum = KoodistoEnum;
  toimipaikkaKooste: ToimipaikkaKooste = null;

  constructor(
    private koosteService: VardaKoosteApiService,
    dateService: VardaDateService
  ) {
    super(dateService);
  }

  ngOnChanges() {
    this.fetchToimipaikka(this.toimipaikkaId);
  }

  fetchToimipaikka(id: number) {
    this.koosteService.getToimipaikkaKooste(id).subscribe(data => {
      this.toimipaikkaKooste = data;
      this.scrollTo.nativeElement.scrollIntoView({behavior: 'smooth', block: 'start'});
    });
  }
}
