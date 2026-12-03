import { Component, Input } from '@angular/core';
import { TyoskentelypaikkaDTO } from 'projects/huoltaja-app/src/app/utilities/models/dto/tyontekija-dto';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { KoodistoEnum, KoodistoPipe, MarkdownTranslatePipe } from 'varda-shared';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle } from '@angular/material/expansion';
import { ExpansionPanelTitleComponent } from '../../../../../utility-components/expansion-panel-title/expansion-panel-title.component';
import { TableRowComponent } from '../../../../../utility-components/table-row/table-row.component';
import { AsyncPipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-tyoskentelypaikka',
    templateUrl: './tyoskentelypaikka.component.html',
    styleUrls: ['./tyoskentelypaikka.component.css'],
    imports: [
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        ExpansionPanelTitleComponent,
        TableRowComponent,
        AsyncPipe,
        TranslatePipe,
        KoodistoPipe,
        MarkdownTranslatePipe
    ]
})
export class TyoskentelypaikkaComponent {
  @Input() tyoskentelypaikka: TyoskentelypaikkaDTO;
  i18n = HuoltajaTranslations;
  koodistoEnum = KoodistoEnum;
  expanded: boolean;

  constructor() { }

  togglePanel(expand: boolean) {
    this.expanded = expand;
  }
}
