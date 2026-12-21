import { Component, Input, OnInit } from '@angular/core';
import {
  HuoltajuussuhdeSimpleDTO,
  MaksutietoDTO
} from 'projects/huoltaja-app/src/app/utilities/models/dto/huoltajuussuhde-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { KoodistoEnum, MarkdownTranslatePipe } from 'varda-shared';
import { MatExpansionPanel, MatExpansionPanelHeader } from '@angular/material/expansion';
import { ExpansionPanelTitleComponent } from '../../../../utility-components/expansion-panel-title/expansion-panel-title.component';
import { TableRowComponent } from '../../../../utility-components/table-row/table-row.component';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-maksutieto',
    templateUrl: './maksutieto.component.html',
    styleUrls: ['./maksutieto.component.css'],
    imports: [
        MatExpansionPanel,
        MatExpansionPanelHeader,
        ExpansionPanelTitleComponent,
        TableRowComponent,
        TranslatePipe,
        MarkdownTranslatePipe
    ]
})
export class MaksutietoComponent implements OnInit {
  @Input() huoltajuussuhde: HuoltajuussuhdeSimpleDTO;
  @Input() maksutieto: MaksutietoDTO;
  i18n = HuoltajaTranslations;
  koodistoEnum = KoodistoEnum;
  expanded = false;
  lapsenNimi: string;

  constructor() { }

  ngOnInit(): void {
    this.lapsenNimi = `${this.huoltajuussuhde.lapsi_sukunimi}, ${this.huoltajuussuhde.lapsi_etunimet}`;
  }
}
