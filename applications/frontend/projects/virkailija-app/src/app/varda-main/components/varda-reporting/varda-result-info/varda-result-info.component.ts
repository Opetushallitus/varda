import { Component, Input } from '@angular/core';
import { VirkailijaTranslations } from '../../../../../assets/i18n/virkailija-translations.enum';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-varda-result-info',
    templateUrl: './varda-result-info.component.html',
    styleUrls: ['./varda-result-info.component.css'],
    imports: [TranslatePipe]
})
export class VardaResultInfoComponent {
  @Input() resultCount: number;
  @Input() filterString: string;

  i18n = VirkailijaTranslations;

  constructor() { }
}
