import { Component } from '@angular/core';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { MatIcon } from '@angular/material/icon';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-login-failed',
    templateUrl: './login-failed.component.html',
    styleUrls: ['./login-failed.component.css', '../login.component.css'],
    imports: [MatIcon, TranslatePipe]
})
export class LoginFailedComponent {
  i18n = HuoltajaTranslations;
  originLink: string = window.origin;
  constructor() { }

}
