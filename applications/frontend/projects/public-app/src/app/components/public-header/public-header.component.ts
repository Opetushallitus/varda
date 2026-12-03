import { Component, Inject, OnInit, DOCUMENT } from '@angular/core';
import { TranslateService, TranslatePipe } from '@ngx-translate/core';

import { BehaviorSubject } from 'rxjs';
import { PublicTranslations } from 'projects/public-app/src/assets/i18n/translations.enum';
import { ResponsiveService } from 'varda-shared';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { AsyncPipe } from '@angular/common';

@Component({
    selector: 'app-public-header',
    templateUrl: './public-header.component.html',
    styleUrls: ['./public-header.component.css'],
    imports: [RouterLink, RouterLinkActive, FormsModule, AsyncPipe, TranslatePipe]
})
export class PublicHeaderComponent implements OnInit {
  translation = PublicTranslations;
  currentLang: string;
  isSmall: BehaviorSubject<boolean>;

  constructor(private translateService: TranslateService,
              private responsiveService: ResponsiveService,
              @Inject(DOCUMENT) private document: Document) { }

  ngOnInit(): void {
    this.currentLang = this.translateService.currentLang;
    this.isSmall = this.responsiveService.getIsSmall();
  }

  changeLanguage(lang: string) {
    if (this.currentLang !== lang) {
      this.translateService.use(lang);
      this.document.documentElement.lang = lang;
      this.currentLang = lang;
    }
  }
}
