import { Component, ElementRef, Input, OnChanges, ViewChild } from '@angular/core';
import { VardaApiService } from '../../../../core/services/varda-api.service';
import { LapsiKooste } from '../../../../utilities/models/dto/varda-henkilohaku-dto.model';
import { VardaUtilityService } from '../../../../core/services/varda-utility.service';
import { UserAccess } from '../../../../utilities/models/varda-user-access.model';
import { KoodistoEnum, VardaDateService, KoodistoValueDirective } from 'varda-shared';
import { VardaResultAbstractComponent } from '../varda-result-abstract.component';
import { VardaKoosteApiService } from 'projects/virkailija-app/src/app/core/services/varda-kooste-api.service';
import { kunnallisetJarjestamismuodot } from '../../varda-henkilo-form/varda-lapsi-form/varda-varhaiskasvatuspaatokset/varda-varhaiskasvatuspaatos/varda-varhaiskasvatuspaatos.component';
import { VardaVakajarjestajaService } from '../../../../core/services/varda-vakajarjestaja.service';
import { VardaVakajarjestajaUi } from '../../../../utilities/models/varda-vakajarjestaja-ui.model';
import { MatCard, MatCardHeader, MatCardTitle, MatCardContent } from '@angular/material/card';
import { VardaTimestampComponent } from '../../varda-henkilo-form/varda-timestamp/varda-timestamp.component';
import { MatIcon } from '@angular/material/icon';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle } from '@angular/material/expansion';
import { VardaShowMoreLessComponent } from '../../../../shared/components/varda-show-more-less/varda-show-more-less.component';
import { SlicePipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-varda-result-lapsi',
    templateUrl: './varda-result-lapsi.component.html',
    styleUrls: ['./varda-result-lapsi.component.css'],
    imports: [
        MatCard,
        MatCardHeader,
        MatCardTitle,
        VardaTimestampComponent,
        MatCardContent,
        MatIcon,
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        KoodistoValueDirective,
        VardaShowMoreLessComponent,
        SlicePipe,
        TranslatePipe
    ]
})
export class VardaResultLapsiComponent extends VardaResultAbstractComponent implements OnChanges {
  @Input() lapsiId: number;
  @Input() userAccess: UserAccess;
  @ViewChild('scrollTo') scrollTo: ElementRef<HTMLElement>;

  koodistoEnum = KoodistoEnum;
  lapsiKooste: LapsiKooste = null;
  selectedVakajarjestaja: VardaVakajarjestajaUi;

  constructor(
    private koosteService: VardaKoosteApiService,
    private vardaApiService: VardaApiService,
    private vardaUtilityService: VardaUtilityService,
    private vakajarjestajaService: VardaVakajarjestajaService,
    dateService: VardaDateService
  ) {
    super(dateService);
    this.selectedVakajarjestaja = this.vakajarjestajaService.getSelectedVakajarjestaja();
  }

  ngOnChanges() {
    this.fetchToimipaikanLapsi(this.lapsiId);
  }

  fetchToimipaikanLapsi(id: number): void {
    this.koosteService.getLapsiKooste(id).subscribe(data => {
      this.lapsiKooste = data;
      this.scrollTo.nativeElement.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  isKunnallinenJarjestamismuoto(jarjetamismuoto: string) {
    return kunnallisetJarjestamismuodot.includes(jarjetamismuoto.toLocaleUpperCase());
  }

  isMaksutietoPermission() {
    // User must have huoltajatieto permission and current organisaatio cannot be PAOS-organisaatio of Lapsi
    // Organisaatio limitation ignored if user have OPH katselija permission
    return this.userAccess.huoltajatiedot.katselija && (
      this.userAccess.oph.katselija ||
      !(this.lapsiKooste.paos_organisaatio_id === this.selectedVakajarjestaja.id));
  }
}
