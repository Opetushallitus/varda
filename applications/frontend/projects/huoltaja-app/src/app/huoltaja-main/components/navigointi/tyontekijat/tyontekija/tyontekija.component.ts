import { Component, Input, ViewEncapsulation } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { TyontekijaDTO } from 'projects/huoltaja-app/src/app/utilities/models/dto/tyontekija-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import {
  TyontekijatiedotContactDialogComponent
} from '../../../utility-components/contact-dialog/tyontekijatiedot-contact-dialog/tyontekijatiedot-contact-dialog.component';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle, MatExpansionPanelDescription, MatAccordion } from '@angular/material/expansion';
import { TutkinnotComponent } from './tutkinnot/tutkinnot.component';
import { PalvelussuhdeComponent } from './palvelussuhde/palvelussuhde.component';
import { TaydennyskoulutusComponent } from './taydennyskoulutus/taydennyskoulutus.component';
import { TranslatePipe } from '@ngx-translate/core';
import { MarkdownTranslatePipe } from 'varda-shared';

@Component({
    selector: 'app-tyontekija',
    templateUrl: './tyontekija.component.html',
    styleUrls: ['./tyontekija.component.css'],
    encapsulation: ViewEncapsulation.None,
    imports: [
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        MatExpansionPanelDescription,
        TutkinnotComponent,
        MatAccordion,
        PalvelussuhdeComponent,
        TaydennyskoulutusComponent,
        TranslatePipe,
        MarkdownTranslatePipe
    ]
})
export class TyontekijaComponent {
  @Input() tyontekija: TyontekijaDTO;
  @Input() first: boolean;
  i18n = HuoltajaTranslations;

  constructor(private dialog: MatDialog) { }


  openDialog(tyontekija?: TyontekijaDTO) {
    this.dialog.open(TyontekijatiedotContactDialogComponent, {
      data: {
        email: tyontekija?.yhteysosoite,
        toimija: tyontekija?.vakajarjestaja_nimi,
        lakkautettu: tyontekija?.aktiivinen_toimija === false
      },
      autoFocus: false
    });
  }
}
