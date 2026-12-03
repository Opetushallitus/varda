import { Component } from '@angular/core';
import { VardaVakajarjestajaService } from 'projects/virkailija-app/src/app/core/services/varda-vakajarjestaja.service';
import { HenkiloRooliEnum } from 'projects/virkailija-app/src/app/utilities/models/enums/henkilorooli.enum';
import { AbstractHenkiloSectionComponent } from '../henkilo-section.abstract';
import { LapsiListDTO } from 'projects/virkailija-app/src/app/utilities/models/dto/varda-lapsi-dto.model';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import { VardaLapsiService } from 'projects/virkailija-app/src/app/core/services/varda-lapsi.service';
import { VardaUtilityService } from 'projects/virkailija-app/src/app/core/services/varda-utility.service';
import { extractCursor } from "../../../../utilities/helper-functions";
import { MatIconButton, MatButton } from '@angular/material/button';
import { MatTooltip } from '@angular/material/tooltip';
import { MatIcon } from '@angular/material/icon';
import { MatFormField, MatLabel, MatSuffix } from '@angular/material/form-field';
import { MatInput } from '@angular/material/input';
import { FormsModule } from '@angular/forms';
import { MatCheckbox } from '@angular/material/checkbox';
import { MatProgressBar } from '@angular/material/progress-bar';
import { VardaHenkiloListComponent } from '../varda-henkilo-list/varda-henkilo-list.component';
import { MatPaginator } from '@angular/material/paginator';
import { AsyncPipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';


@Component({
    selector: 'app-varda-lapsi-section',
    templateUrl: './varda-lapsi-section.component.html',
    styleUrls: ['./varda-lapsi-section.component.css', '../varda-main-frame.component.css'],
    imports: [
        MatIconButton,
        MatTooltip,
        MatIcon,
        MatFormField,
        MatLabel,
        MatInput,
        FormsModule,
        MatButton,
        MatSuffix,
        MatCheckbox,
        MatProgressBar,
        VardaHenkiloListComponent,
        MatPaginator,
        AsyncPipe,
        TranslatePipe
    ]
})
export class VardaLapsiSectionComponent extends AbstractHenkiloSectionComponent {
  i18n = VirkailijaTranslations;
  constructor(
    private utilityService: VardaUtilityService,
    private vakajarjestajaService: VardaVakajarjestajaService,
    private lapsiService: VardaLapsiService
  ) {
    super(utilityService);

    this.subscriptions.push(this.lapsiService.listenLapsiListUpdate().subscribe(() => this.getHenkilot()));
  }

  getHenkilot(): void {
    this.henkilot = null;
    this.isLoading.next(true);

    const selectedVakajarjestaja = this.vakajarjestajaService.getSelectedVakajarjestaja();
    this.lapsiService.getVakajarjestajaLapset(selectedVakajarjestaja.id, this.getFilter()).subscribe({
      next: henkiloData => {
        this.henkilot = henkiloData.results;
        this.resultCount = henkiloData.count;
        this.nextCursor = extractCursor(henkiloData.next);
        this.prevCursor = extractCursor(henkiloData.previous);
      },
      error: (err) => console.error(err)
    }).add(() => setTimeout(() => this.isLoading.next(false), 500));

  }

  addHenkilo(): void {
    this.openHenkiloForm.emit({ rooli: HenkiloRooliEnum.lapsi });
  }

  openHenkilo(suhde: LapsiListDTO): void {
    this.openHenkiloForm.emit({ ...suhde, rooli: HenkiloRooliEnum.lapsi });
  }
}
