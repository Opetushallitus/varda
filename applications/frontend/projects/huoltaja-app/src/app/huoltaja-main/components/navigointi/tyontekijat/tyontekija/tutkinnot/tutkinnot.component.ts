import { Component, Input } from '@angular/core';
import { TutkintoDTO } from 'projects/huoltaja-app/src/app/utilities/models/dto/tyontekija-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { KoodistoEnum, KoodistoValueDirective } from 'varda-shared';
import { MatTooltip } from '@angular/material/tooltip';
import { MatIcon } from '@angular/material/icon';
import { MatList, MatListItem } from '@angular/material/list';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-tutkinnot',
    templateUrl: './tutkinnot.component.html',
    styleUrls: ['./tutkinnot.component.css'],
    imports: [MatTooltip, MatIcon, MatList, MatListItem, KoodistoValueDirective, TranslatePipe]
})
export class TutkinnotComponent {
  @Input() tutkinnot: Array<TutkintoDTO>;
  i18n = HuoltajaTranslations;
  koodistoEnum = KoodistoEnum;

  constructor() { }

}
