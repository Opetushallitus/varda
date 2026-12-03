import { Component, Inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogTitle, MatDialogContent, MatDialogActions, MatDialogClose } from '@angular/material/dialog';
import { HuoltajaTranslations } from 'projects/huoltaja-app/src/assets/i18n/translations.enum';
import { TranslatePipe } from '@ngx-translate/core';
import { MarkdownTranslatePipe } from 'varda-shared';

@Component({
    selector: 'app-contact-dialog',
    templateUrl: './contact-dialog.component.html',
    styleUrls: ['./contact-dialog.component.css'],
    imports: [MatDialogTitle, MatDialogContent, MatDialogActions, MatDialogClose, TranslatePipe, MarkdownTranslatePipe]
})
export class ContactDialogComponent {
  i18n = HuoltajaTranslations;

  constructor(@Inject(MAT_DIALOG_DATA) public data: any) { }
}
