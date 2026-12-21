import { Component, Input } from '@angular/core';
import { HuoltajaApiService } from 'projects/huoltaja-app/src/app/services/huoltaja-api.service';
import { HenkilotiedotDTO } from 'projects/huoltaja-app/src/app/utilities/models/dto/henkilo-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { Observable } from 'rxjs';
import { KoodistoEnum, MarkdownTranslatePipe, VardaDate } from 'varda-shared';
import { MatIcon } from '@angular/material/icon';
import { MatExpansionPanel } from '@angular/material/expansion';
import { TableRowComponent } from '../../utility-components/table-row/table-row.component';
import { AsyncPipe } from '@angular/common';

@Component({
    selector: 'app-henkilotiedot',
    templateUrl: './henkilotiedot.component.html',
    styleUrls: ['./henkilotiedot.component.css'],
    imports: [MatIcon, MatExpansionPanel, TableRowComponent, AsyncPipe, MarkdownTranslatePipe, VardaDate]
})
export class HenkilotiedotComponent {
  @Input() hideSyntymaPvm = false;

  henkilotiedot$: Observable<HenkilotiedotDTO>;
  i18n = HuoltajaTranslations;
  koodistoEnum = KoodistoEnum;

  constructor(private huoltajaApiService: HuoltajaApiService) {
    this.henkilotiedot$ = this.huoltajaApiService.getHenkilotiedot();
  }
}
