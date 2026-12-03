import { Component, Inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogTitle, MatDialogContent, MatDialogActions, MatDialogClose } from '@angular/material/dialog';
import { VardaTiedonsiirtoDTO } from 'projects/virkailija-app/src/app/utilities/models/dto/varda-tiedonsiirto-dto.model';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import { KoodistoEnum, KoodistoValueDirective } from 'varda-shared';
import { MatButton } from '@angular/material/button';
import { JsonPipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

export interface TiedonsiirtoDialogData {
  tiedonsiirto: VardaTiedonsiirtoDTO;
}

@Component({
    selector: 'app-tiedonsiirto-modal',
    templateUrl: './tiedonsiirto-dialog.component.html',
    styleUrls: ['./tiedonsiirto-dialog.component.css'],
    imports: [
        MatDialogTitle,
        MatDialogContent,
        KoodistoValueDirective,
        MatDialogActions,
        MatButton,
        MatDialogClose,
        JsonPipe,
        TranslatePipe
    ]
})
export class TiedonsiirtoDialogComponent {
  i18n = VirkailijaTranslations;
  koodistoEnum = KoodistoEnum;
  tiedonsiirto: VardaTiedonsiirtoDTO;

  constructor(@Inject(MAT_DIALOG_DATA) private data: TiedonsiirtoDialogData) {
    this.tiedonsiirto = data.tiedonsiirto;

  }

  toJSON(jsonString: string) {
    try {
      return JSON.parse(jsonString);
    } catch (e) {
      console.log(e);
      return undefined;
    }
  }
}
