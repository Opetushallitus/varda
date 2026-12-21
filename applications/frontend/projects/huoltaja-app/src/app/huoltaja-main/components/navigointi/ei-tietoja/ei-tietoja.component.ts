import { Component } from '@angular/core';
import { HuoltajaApiService } from 'projects/huoltaja-app/src/app/services/huoltaja-api.service';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { Observable } from 'rxjs';
import { UserHuollettavaDTO } from 'varda-shared';
import { HenkilotiedotComponent } from '../henkilotiedot/henkilotiedot.component';
import { MatExpansionPanel } from '@angular/material/expansion';
import { MatIcon } from '@angular/material/icon';
import { AsyncPipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-ei-tietoja',
    templateUrl: './ei-tietoja.component.html',
    styleUrls: ['./ei-tietoja.component.css'],
    imports: [HenkilotiedotComponent, MatExpansionPanel, MatIcon, AsyncPipe, TranslatePipe]
})
export class EiTietojaComponent {
  i18n = HuoltajaTranslations;
  henkilot$: Observable<Array<UserHuollettavaDTO>>;

  constructor(private huoltajaService: HuoltajaApiService) {
    this.henkilot$ = this.huoltajaService.getHenkilot();
  }

}
