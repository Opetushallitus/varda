import { Component, OnInit } from '@angular/core';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { environment } from 'projects/huoltaja-app/src/environments/environment';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-login',
    templateUrl: './login.component.html',
    styleUrls: ['./login.component.css'],
    imports: [TranslatePipe]
})
export class LoginComponent implements OnInit {
  i18n = HuoltajaTranslations;
  loginURL = `${environment.huoltajaBackendUrl}/accounts/huoltaja-login?next=/varda/`;

  ngOnInit(): void {
    window.location.href = this.loginURL;
  }
}
