import { Component } from '@angular/core';
import { PulssiTranslations } from '../../../assets/i18n/translations.enum';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-not-found',
    templateUrl: './not-found.component.html',
    styleUrls: ['./not-found.component.css'],
    imports: [TranslatePipe]
})
export class NotFoundComponent {
  translations = PulssiTranslations;

  constructor() { }
}
