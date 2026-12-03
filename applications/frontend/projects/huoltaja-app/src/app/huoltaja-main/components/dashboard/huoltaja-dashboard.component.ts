import { Component } from '@angular/core';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { RouterOutlet } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-huoltaja-dashboard',
    templateUrl: './huoltaja-dashboard.component.html',
    styleUrls: ['./huoltaja-dashboard.component.css'],
    imports: [RouterOutlet, TranslatePipe]
})
export class HuoltajaDashboardComponent {
  i18n = HuoltajaTranslations;

  constructor() { }

}
