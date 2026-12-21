import { Component } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { LoginErrorType } from 'projects/virkailija-app/src/app/core/auth/auth.guard';
import { MatIcon } from '@angular/material/icon';

@Component({
    selector: 'app-varda-login-failed',
    templateUrl: './login-failed.component.html',
    styleUrls: ['../login-page.component.css', './login-failed.component.css'],
    imports: [MatIcon]
})
export class LoginFailedComponent {
  errorType = LoginErrorType;
  opintopolkuName = window.location.host;
  fragment: LoginErrorType = this.errorType.unknown;

  constructor(private route: ActivatedRoute) {
    this.route.fragment.subscribe((fragment: LoginErrorType) =>
      Object.values(LoginErrorType).includes(fragment) ? this.fragment = fragment : this.fragment
    );
  }
}
