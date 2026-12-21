import { Component, OnDestroy } from '@angular/core';
import { VardaCookieEnum } from 'projects/virkailija-app/src/app/utilities/models/enums/varda-cookie.enum';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import { MatIcon } from '@angular/material/icon';
import { MatDialogClose, MatDialogTitle, MatDialogContent } from '@angular/material/dialog';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-puutteelliset-dialog',
    templateUrl: './puutteelliset-dialog.component.html',
    styleUrls: ['./puutteelliset-dialog.component.css'],
    imports: [MatIcon, MatDialogClose, MatDialogTitle, MatDialogContent, RouterLink, TranslatePipe]
})
export class PuutteellisetDialogComponent implements OnDestroy {
  i18n = VirkailijaTranslations;

  ngOnDestroy() {
    sessionStorage.setItem(VardaCookieEnum.puutteelliset_warning, 'seen');
  }
}
