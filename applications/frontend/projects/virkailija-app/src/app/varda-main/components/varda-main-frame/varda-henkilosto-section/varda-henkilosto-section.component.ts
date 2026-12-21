import {Component} from '@angular/core';
import {VardaVakajarjestajaService} from 'projects/virkailija-app/src/app/core/services/varda-vakajarjestaja.service';
import {HenkiloRooliEnum} from 'projects/virkailija-app/src/app/utilities/models/enums/henkilorooli.enum';
import {VardaHenkilostoApiService} from 'projects/virkailija-app/src/app/core/services/varda-henkilosto.service';
import {AbstractHenkiloSectionComponent} from '../henkilo-section.abstract';
import {TyontekijaListDTO} from 'projects/virkailija-app/src/app/utilities/models/dto/varda-tyontekija-dto.model';
import {VirkailijaTranslations} from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import {VardaUtilityService} from 'projects/virkailija-app/src/app/core/services/varda-utility.service';
import {extractCursor} from "../../../../utilities/helper-functions";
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
    selector: 'app-varda-henkilosto-section',
    templateUrl: './varda-henkilosto-section.component.html',
    styleUrls: ['./varda-henkilosto-section.component.css', '../varda-main-frame.component.css'],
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
export class VardaHenkilostoSectionComponent extends AbstractHenkiloSectionComponent {
  i18n = VirkailijaTranslations;

  constructor(
    private utilityService: VardaUtilityService,
    private henkilostoService: VardaHenkilostoApiService,
    private vardaVakajarjestajaService: VardaVakajarjestajaService
  ) {
    super(utilityService);

    this.subscriptions.push(this.henkilostoService.listenHenkilostoListUpdate().subscribe(() => this.getHenkilot()));
  }

  getHenkilot(): void {
    this.henkilot = null;
    this.isLoading.next(true);
    const selectedVakajarjestaja = this.vardaVakajarjestajaService.getSelectedVakajarjestaja();
    this.henkilostoService.getVakajarjestajaTyontekijat(selectedVakajarjestaja.id, this.getFilter()).subscribe({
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
    this.openHenkiloForm.emit({rooli: HenkiloRooliEnum.tyontekija});
  }

  openHenkilo(suhde: TyontekijaListDTO): void {
    this.openHenkiloForm.emit({...suhde, rooli: HenkiloRooliEnum.tyontekija});
  }

}
