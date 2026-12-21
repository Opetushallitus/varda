import { Component, Inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogTitle, MatDialogContent, MatDialogActions, MatDialogClose } from '@angular/material/dialog';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { MatIcon } from '@angular/material/icon';
import { TranslatePipe } from '@ngx-translate/core';
import { MarkdownTranslatePipe } from 'varda-shared';

@Component({
    selector: 'app-varhaiskasvatustiedot-contact-dialog',
    templateUrl: './varhaiskasvatustiedot-contact-dialog.component.html',
    styleUrls: ['./varhaiskasvatustiedot-contact-dialog.component.css', '../contact-dialog.component.css'],
    imports: [
        MatDialogTitle,
        MatDialogContent,
        MatIcon,
        MatDialogActions,
        MatDialogClose,
        TranslatePipe,
        MarkdownTranslatePipe
    ]
})
export class VarhaiskasvatustiedotContactDialogComponent {
  i18n = HuoltajaTranslations;

  constructor(@Inject(MAT_DIALOG_DATA) public data: any) { }
}
