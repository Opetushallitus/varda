import { Component, Input } from '@angular/core';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { KoodistoEnum, KoodistoValueDirective } from 'varda-shared';
import { MatTooltip } from '@angular/material/tooltip';
import { MatIcon } from '@angular/material/icon';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-table-row',
    templateUrl: './table-row.component.html',
    styleUrls: ['./table-row.component.css'],
    imports: [KoodistoValueDirective, MatTooltip, MatIcon, TranslatePipe]
})
export class TableRowComponent {
  @Input() header: string;
  @Input() tooltip: string;
  @Input() content: string;
  @Input() koodisto: KoodistoEnum;
  @Input() format: 'short' | 'long' = 'short';
  i18n = HuoltajaTranslations;

  constructor() { }
}
