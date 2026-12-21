import { Routes } from '@angular/router';
import { HuoltajaTranslations } from '../assets/i18n/translations.enum';
import { HuoltajaAuthGuard } from './huoltaja-auth.guard';
import { HuoltajaDashboardComponent } from './huoltaja-main/components/dashboard/huoltaja-dashboard.component';
import { LoginFailedComponent } from './huoltaja-main/components/login/login-failed/login-failed.component';
import { LoginComponent } from './huoltaja-main/components/login/login.component';
import { EiTietojaComponent } from './huoltaja-main/components/navigointi/ei-tietoja/ei-tietoja.component';
import { HuoltajuussuhteetComponent } from './huoltaja-main/components/navigointi/huoltajuussuhteet/huoltajuussuhteet.component';
import { NavigointiComponent } from './huoltaja-main/components/navigointi/navigointi.component';
import { TyontekijatComponent } from './huoltaja-main/components/navigointi/tyontekijat/tyontekijat.component';
import { VarhaiskasvatustiedotComponent } from './huoltaja-main/components/navigointi/varhaiskasvatustiedot/varhaiskasvatustiedot.component';

export const routes: Routes = [
  {
    path: '',
    component: HuoltajaDashboardComponent,
    children: [
      {
        path: '',
        component: NavigointiComponent,
        canActivate: [HuoltajaAuthGuard],
        children: [
          {
            path: 'varhaiskasvatustiedot',
            data: { title: HuoltajaTranslations.varhaiskasvatustiedot },
            component: VarhaiskasvatustiedotComponent
          },
          {
            path: 'tyontekijatiedot',
            data: { title: HuoltajaTranslations.tyontekijatiedot },
            component: TyontekijatComponent
          },
          {
            path: 'huoltajuussuhteet',
            data: { title: HuoltajaTranslations.huoltajuussuhteet },
            component: HuoltajuussuhteetComponent
          },
          {
            path: 'ei-tietoja',
            data: { title: HuoltajaTranslations.ei_tietoja },
            component: EiTietojaComponent
          }
        ]
      },
      {
        path: 'login',
        data: { title: HuoltajaTranslations.login_header },
        component: LoginComponent
      },
      {
        path: 'login-failed',
        data: { title: HuoltajaTranslations.login_failed_header },
        component: LoginFailedComponent
      },
      {
        path: '**',
        redirectTo: ''
      },
    ]
  },

];