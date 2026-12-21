import { Component } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { HuoltajaApiService } from 'projects/huoltaja-app/src/app/services/huoltaja-api.service';
import { HuoltajatiedotSimpleDTO } from 'projects/huoltaja-app/src/app/utilities/models/dto/huoltajuussuhde-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { Observable } from 'rxjs';
import { ContactDialogComponent } from '../../utility-components/contact-dialog/contact-dialog.component';
import { HenkilotiedotComponent } from '../henkilotiedot/henkilotiedot.component';
import { MatIcon } from '@angular/material/icon';
import { MatAccordion } from '@angular/material/expansion';
import { HuoltajuussuhdeComponent } from './huoltajuussuhde/huoltajuussuhde.component';
import { AsyncPipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';
import { MarkdownTranslatePipe } from 'varda-shared';

@Component({
    selector: 'app-huoltajuussuhteet',
    templateUrl: './huoltajuussuhteet.component.html',
    styleUrls: ['./huoltajuussuhteet.component.css'],
    imports: [HenkilotiedotComponent, MatIcon, MatAccordion, HuoltajuussuhdeComponent, AsyncPipe, TranslatePipe, MarkdownTranslatePipe]
})
export class HuoltajuussuhteetComponent {
  huoltajatiedot$: Observable<HuoltajatiedotSimpleDTO>;
  i18n = HuoltajaTranslations;

  constructor(
    private huoltajaApiService: HuoltajaApiService,
    private dialog: MatDialog
  ) {
    this.huoltajatiedot$ = this.huoltajaApiService.getHuoltajatiedot();
  }

  openDialog(title: string, content: string) {
    this.dialog.open(ContactDialogComponent, { data: { title, content }, autoFocus: false });
  }
}
