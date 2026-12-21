import { Component, Input, OnDestroy, OnInit } from '@angular/core';
import { VardaRaportitService } from 'projects/virkailija-app/src/app/core/services/varda-raportit.service';
import { VardaVakajarjestajaService } from 'projects/virkailija-app/src/app/core/services/varda-vakajarjestaja.service';
import { VardaVakajarjestajaUi } from 'projects/virkailija-app/src/app/utilities/models';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import { Observable, Subscription } from 'rxjs';
import { MatFormField, MatLabel } from '@angular/material/form-field';
import { MatSelect } from '@angular/material/select';
import { FormsModule } from '@angular/forms';
import { MatOption } from '@angular/material/autocomplete';
import { MatIcon } from '@angular/material/icon';
import { AsyncPipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-tiedonsiirto-filter',
    templateUrl: './tiedonsiirto-filter.component.html',
    styleUrls: ['./tiedonsiirto-filter.component.css'],
    imports: [MatFormField, MatLabel, MatSelect, FormsModule, MatOption, MatIcon, AsyncPipe, TranslatePipe]
})
export class TiedonsiirtoFilterComponent implements OnInit, OnDestroy {
  @Input() oph: boolean;
  vakajarjestajat$: Observable<Array<VardaVakajarjestajaUi>>;

  i18n = VirkailijaTranslations;
  selectedVakajarjestajat: Array<number>;
  subscriptions: Array<Subscription> = [];

  constructor(
    private raportitService: VardaRaportitService,
    private vakajarjestajaService: VardaVakajarjestajaService,
  ) { }

  ngOnInit(): void {
    if (this.oph) {
      this.vakajarjestajat$ = this.vakajarjestajaService.getVakajarjestajat();
    }

    this.subscriptions.push(
      this.raportitService.getSelectedVakajarjestajat().subscribe(selectedVakajarjetajat =>
        this.selectedVakajarjestajat = selectedVakajarjetajat || [this.vakajarjestajaService.getSelectedVakajarjestaja().id]
      )
    );
  }

  ngOnDestroy() {
    this.subscriptions.forEach(sub => sub.unsubscribe());
  }

  saveSelectedVakajarjestajat(selectedVakajarjestajat: Array<number>) {
    this.raportitService.setSelectedVakajarjestajat(selectedVakajarjestajat);
  }
}
