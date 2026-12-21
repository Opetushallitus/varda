import { Component, Input, OnInit, ViewEncapsulation } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { HuoltajaApiService } from 'projects/huoltaja-app/src/app/services/huoltaja-api.service';
import { HuoltajuussuhdeSimpleDTO } from 'projects/huoltaja-app/src/app/utilities/models/dto/huoltajuussuhde-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import {
  HuoltajuussuhteetContactDialogComponent
} from '../../../utility-components/contact-dialog/huoltajuussuhteet-contact-dialog/huoltajuussuhteet-contact-dialog.component';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle, MatExpansionPanelDescription, MatAccordion } from '@angular/material/expansion';
import { MaksutietoComponent } from './maksutieto/maksutieto.component';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-huoltajuussuhde',
    templateUrl: './huoltajuussuhde.component.html',
    styleUrls: ['./huoltajuussuhde.component.css'],
    encapsulation: ViewEncapsulation.None,
    imports: [
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        MatExpansionPanelDescription,
        MatAccordion,
        MaksutietoComponent,
        TranslatePipe
    ]
})
export class HuoltajuussuhdeComponent implements OnInit {
  @Input() huoltajuussuhde: HuoltajuussuhdeSimpleDTO;
  i18n = HuoltajaTranslations;

  constructor(private dialog: MatDialog, private huoltajaApiService: HuoltajaApiService) { }

  ngOnInit(): void {
    this.huoltajaApiService.sortByAlkamisPaattymisPvm(this.huoltajuussuhde.maksutiedot);
  }

  openDialog(huoltajuussuhde?: HuoltajuussuhdeSimpleDTO) {
    this.dialog.open(HuoltajuussuhteetContactDialogComponent, {
      data: {
        email: huoltajuussuhde?.yhteysosoite,
        toimija: huoltajuussuhde?.organisaatio_nimi,
        lakkautettu: huoltajuussuhde?.aktiivinen_toimija === false
      },
      autoFocus: false
    });
  }
}
