import { Component, OnDestroy, ViewEncapsulation } from '@angular/core';
import { Router, NavigationEnd, RouterLink, RouterOutlet } from '@angular/router';
import { VardaRaportitService } from 'projects/virkailija-app/src/app/core/services/varda-raportit.service';
import { VardaVakajarjestajaService } from 'projects/virkailija-app/src/app/core/services/varda-vakajarjestaja.service';
import { VardaVakajarjestajaUi } from 'projects/virkailija-app/src/app/utilities/models';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import { Subscription } from 'rxjs';
import { filter } from 'rxjs/operators';
import { MatButtonToggleGroup, MatButtonToggle } from '@angular/material/button-toggle';
import { MatIcon } from '@angular/material/icon';
import { TranslatePipe } from '@ngx-translate/core';



@Component({
    selector: 'app-varda-tiedonsiirrot',
    templateUrl: './varda-tiedonsiirrot.component.html',
    styleUrls: [
        './varda-tiedonsiirrot.component.css',
        '../varda-raportit.component.css'
    ],
    encapsulation: ViewEncapsulation.None,
    imports: [MatButtonToggleGroup, MatButtonToggle, RouterLink, MatIcon, RouterOutlet, TranslatePipe]
})
export class VardaTiedonsiirrotComponent implements OnDestroy {
  i18n = VirkailijaTranslations;
  activeLink: string;
  selectedVakajarjestaja: VardaVakajarjestajaUi;
  subscriptions: Array<Subscription> = [];

  constructor(
    private router: Router,
    private vakajarjestajaService: VardaVakajarjestajaService,
    private raportitService: VardaRaportitService,
  ) {
    this.selectedVakajarjestaja = this.vakajarjestajaService.getSelectedVakajarjestaja();

    this.subscriptions.push(
      this.router.events.pipe(filter(event => event instanceof NavigationEnd)).subscribe(
        () => this.setPage()
      ),
    );

    this.setPage();
  }

  ngOnDestroy() {
    this.subscriptions.forEach(sub => sub.unsubscribe());
    this.raportitService.setSelectedVakajarjestajat(null);
  }

  setPage() {
    this.activeLink = this.router.url.split('?').shift().split('/').pop();
  }
}
