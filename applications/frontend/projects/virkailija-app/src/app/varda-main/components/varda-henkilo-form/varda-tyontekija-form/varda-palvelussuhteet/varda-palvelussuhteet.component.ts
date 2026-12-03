import { Component, Input, OnInit, QueryList, ViewChildren } from '@angular/core';
import { UserAccess } from 'projects/virkailija-app/src/app/utilities/models/varda-user-access.model';
import { VardaPalvelussuhdeComponent } from './varda-palvelussuhde/varda-palvelussuhde.component';
import { VardaHenkilostoApiService } from 'projects/virkailija-app/src/app/core/services/varda-henkilosto.service';
import { VardaToimipaikkaMinimalDto } from 'projects/virkailija-app/src/app/utilities/models/dto/varda-toimipaikka-dto.model';
import { VardaFormListAbstractComponent } from '../../varda-form-list-abstract.component';
import { TyontekijaPalvelussuhde } from '../../../../../utilities/models/dto/varda-henkilohaku-dto.model';
import { sortByAlkamisPvm } from '../../../../../utilities/helper-functions';
import { VardaUtilityService } from '../../../../../core/services/varda-utility.service';
import { ModelNameEnum } from '../../../../../utilities/models/enums/model-name.enum';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle, MatExpansionPanelDescription, MatAccordion } from '@angular/material/expansion';
import { MatIcon } from '@angular/material/icon';
import { VardaShowMoreLessComponent } from '../../../../../shared/components/varda-show-more-less/varda-show-more-less.component';
import { SlicePipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-varda-palvelussuhteet',
    templateUrl: './varda-palvelussuhteet.component.html',
    styleUrls: [
        './varda-palvelussuhteet.component.css',
        '../varda-tyontekija-form.component.css',
        '../../varda-henkilo-form.component.css'
    ],
    imports: [
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        MatExpansionPanelDescription,
        MatIcon,
        MatAccordion,
        VardaPalvelussuhdeComponent,
        VardaShowMoreLessComponent,
        SlicePipe,
        TranslatePipe
    ]
})
export class VardaPalvelussuhteetComponent extends VardaFormListAbstractComponent<TyontekijaPalvelussuhde> implements OnInit {
  @ViewChildren(VardaPalvelussuhdeComponent) objectElements: QueryList<VardaPalvelussuhdeComponent>;
  @Input() toimipaikkaAccess: UserAccess;
  @Input() henkilonToimipaikka: VardaToimipaikkaMinimalDto;

  modelName = ModelNameEnum.PALVELUSSUHDE;

  constructor(private henkilostoService: VardaHenkilostoApiService, utilityService: VardaUtilityService) {
    super(utilityService);
  }

  ngOnInit() {
  	super.ngOnInit();
    this.objectList = this.henkilostoService.activeTyontekija.getValue().palvelussuhteet.sort(sortByAlkamisPvm);
  }

  updateActiveObject() {
    const activeTyontekija = this.henkilostoService.activeTyontekija.getValue();
    this.henkilostoService.activeTyontekija.next({...activeTyontekija, palvelussuhteet: this.objectList});
  }
}
