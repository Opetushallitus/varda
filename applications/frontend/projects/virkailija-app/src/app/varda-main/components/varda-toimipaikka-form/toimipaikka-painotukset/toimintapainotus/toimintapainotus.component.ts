import { Component, OnInit } from '@angular/core';
import { FormControl, FormGroup, Validators, FormsModule, ReactiveFormsModule } from '@angular/forms';
import { TranslateService, TranslatePipe } from '@ngx-translate/core';
import { DateTime } from 'luxon';
import { VardaErrorMessageService } from 'projects/virkailija-app/src/app/core/services/varda-error-message.service';
import { VardaSnackBarService } from 'projects/virkailija-app/src/app/core/services/varda-snackbar.service';
import { VardaVakajarjestajaApiService } from 'projects/virkailija-app/src/app/core/services/varda-vakajarjestaja-api.service';
import { ToiminnallinenPainotusDTO } from 'projects/virkailija-app/src/app/utilities/models/dto/varda-toimipaikka-dto.model';
import { Lahdejarjestelma } from 'projects/virkailija-app/src/app/utilities/models/enums/hallinnointijarjestelma';
import { KoodistoDTO, KoodistoEnum, KoodistoSortBy, VardaDateService, VardaKoodistoService, KoodistoValueDirective, VardaDate } from 'varda-shared';
import { PainotusAbstractComponent } from '../painotus.abstract';
import { VardaModalService } from '../../../../../core/services/varda-modal.service';
import { finalize } from 'rxjs';
import { VardaUtilityService } from '../../../../../core/services/varda-utility.service';
import { ModelNameEnum } from '../../../../../utilities/models/enums/model-name.enum';
import { RoboIdComponent } from '../../../../../shared/components/robo-id/robo-id.component';
import { MatExpansionPanel, MatExpansionPanelHeader, MatExpansionPanelTitle } from '@angular/material/expansion';
import { VardaFormErrorIconComponent } from '../../../varda-form-error-icon/varda-form-error-icon.component';
import { VardaTimestampComponent } from '../../../varda-henkilo-form/varda-timestamp/varda-timestamp.component';
import { VardaFormErrorListComponent } from '../../../varda-form-error-list/varda-form-error-list.component';
import { VardaFormFieldComponent } from '../../../../../shared/components/varda-form-field/varda-form-field.component';
import { VardaDatepickerComponent } from '../../../../../shared/components/varda-datepicker/varda-datepicker.component';
import { VardaErrorFieldComponent } from '../../../../../shared/components/varda-error-field/varda-error-field.component';
import { MatIcon } from '@angular/material/icon';
import { VardaActionRowComponent } from '../../../../../shared/components/varda-action-row/varda-action-row.component';

@Component({
    selector: 'app-toimintapainotus',
    templateUrl: './toimintapainotus.component.html',
    styleUrls: [
        './toimintapainotus.component.css',
        '../toimipaikka-painotukset.component.css',
        '../../varda-toimipaikka-form.component.css'
    ],
    imports: [
        RoboIdComponent,
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        VardaFormErrorIconComponent,
        KoodistoValueDirective,
        VardaTimestampComponent,
        FormsModule,
        ReactiveFormsModule,
        VardaFormErrorListComponent,
        VardaFormFieldComponent,
        VardaDatepickerComponent,
        VardaErrorFieldComponent,
        MatIcon,
        VardaActionRowComponent,
        TranslatePipe,
        VardaDate
    ]
})
export class ToimintapainotusComponent extends PainotusAbstractComponent<ToiminnallinenPainotusDTO> implements OnInit {
  toiminnallinenPainotusKoodisto: KoodistoDTO;
  modelName = ModelNameEnum.TOIMINNALLINEN_PAINOTUS;

  constructor(
    protected translateService: TranslateService,
    protected vakajarjestajaApiService: VardaVakajarjestajaApiService,
    protected snackBarService: VardaSnackBarService,
    private koodistoService: VardaKoodistoService,
    utilityService: VardaUtilityService,
    modalService: VardaModalService
  ) {
    super(translateService, vakajarjestajaApiService, snackBarService, modalService, utilityService);
  }

  ngOnInit() {
    super.ngOnInit();
    this.subscriptions.push(
      this.koodistoService.getKoodisto(KoodistoEnum.toiminnallinenpainotus, KoodistoSortBy.name).subscribe(result =>
        this.toiminnallinenPainotusKoodisto = result)
    );
  }

  initForm() {
    this.formGroup = new FormGroup({
      lahdejarjestelma: new FormControl(this.currentObject?.lahdejarjestelma || Lahdejarjestelma.kayttoliittyma),
      id: new FormControl(this.currentObject?.id),
      toimintapainotus_koodi: new FormControl(this.currentObject?.toimintapainotus_koodi, Validators.required),
      alkamis_pvm: new FormControl(
        this.currentObject?.alkamis_pvm
          ? DateTime.fromFormat(this.currentObject.alkamis_pvm, VardaDateService.vardaApiDateFormat, VardaDateService.uiDateTimezone)
          : null,
        Validators.required
      ),
      paattymis_pvm: new FormControl(
        this.currentObject?.paattymis_pvm
          ? DateTime.fromFormat(this.currentObject.paattymis_pvm, VardaDateService.vardaApiDateFormat, VardaDateService.uiDateTimezone)
          : null,
        this.toimipaikka?.paattymis_pvm ? Validators.required : null
      ),
    });

    this.initDateFilters();
  }

  savePainotus(form: FormGroup, wasPending?: boolean) {
    this.isSubmitting = true;
    form.markAllAsTouched();
    this.errorService.resetErrorList();

    if (VardaErrorMessageService.formIsValid(form)) {
      const painotusJson: ToiminnallinenPainotusDTO = {
        ...form.value,
        toimipaikka: this.toimipaikka?.id ? this.vakajarjestajaApiService.getToimipaikkaUrl(this.toimipaikka.id) : null,
        alkamis_pvm: form.value.alkamis_pvm.toFormat(VardaDateService.vardaApiDateFormat),
        paattymis_pvm: form.value.paattymis_pvm?.toFormat(VardaDateService.vardaApiDateFormat) || null
      };

      if (!this.toimipaikka?.id) {
        this.savePending = true;
        this.currentObject = { ...painotusJson };
        return this.disableForm();
      }

      const observable = this.currentObject && !wasPending ? this.vakajarjestajaApiService.updateToimintapainotus(painotusJson) :
        this.vakajarjestajaApiService.createToimintapainotus(painotusJson);
      this.subscriptions.push(
        observable.pipe(
          finalize(() => this.disableSubmit())
        ).subscribe({
          next: result => {
            if (!this.currentObject || wasPending) {
              // Close panel if object was created
              this.togglePanel(false);
            }

            this.snackBarService.success(this.i18n.painotukset_toimintapainotus_save_success);
            this.vakajarjestajaApiService.sendToimipaikkaListUpdate();
            this.currentObject = result;
            this.addObject.emit(this.currentObject);
          },
          error: err => {
            this.errorService.handleError(err, this.snackBarService);
            if (wasPending) {
              this.enableForm();
            }
          }
        })
      );
    } else {
      this.disableSubmit();
    }
  }

  deletePainotus() {
    this.subscriptions.push(
      this.vakajarjestajaApiService.deleteToimintapainotus(this.currentObject.id).subscribe({
        next: () => {
          this.togglePanel(false);
          this.snackBarService.warning(this.i18n.painotukset_toimintapainotus_delete_success);
          this.vakajarjestajaApiService.sendToimipaikkaListUpdate();
          this.deleteObject.emit(this.currentObject.id);
        },
        error: err => this.errorService.handleError(err, this.snackBarService)
      })
    );
  }
}
