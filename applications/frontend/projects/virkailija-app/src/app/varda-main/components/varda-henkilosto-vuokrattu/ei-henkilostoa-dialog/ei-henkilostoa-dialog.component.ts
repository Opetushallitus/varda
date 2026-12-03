import { Component, Inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogTitle, MatDialogContent, MatDialogActions, MatDialogClose } from '@angular/material/dialog';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-ei-henkilostoa-dialog',
    templateUrl: './ei-henkilostoa-dialog.component.html',
    styleUrls: ['./ei-henkilostoa-dialog.component.css'],
    imports: [MatDialogTitle, MatDialogContent, MatDialogActions, MatDialogClose, TranslatePipe]
})
export class EiHenkilostoaDialogComponent {
  i18n = VirkailijaTranslations;

  constructor(@Inject(MAT_DIALOG_DATA) public data: any) { }
}
