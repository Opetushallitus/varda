import { Component, OnInit } from '@angular/core';
import { FilterStringParam, FilterStringType, VardaSearchAbstractComponent } from '../varda-search-abstract.component';
import { CodeDTO, KoodistoDTO, VardaDateService, VardaKoodistoService, KoodistoValueDirective, MarkdownTranslatePipe } from 'varda-shared';
import { BreakpointObserver } from '@angular/cdk/layout';
import { TranslateService, TranslatePipe } from '@ngx-translate/core';
import { DateTime } from 'luxon';
import { VardaVakajarjestajaService } from '../../../../core/services/varda-vakajarjestaja.service';
import { AuthService } from '../../../../core/auth/auth.service';
import { PaginatorParams, VardaResultListComponent } from '../varda-result-list/varda-result-list.component';
import { VardaKoosteApiService } from 'projects/virkailija-app/src/app/core/services/varda-kooste-api.service';
import { ViewAccess } from 'projects/virkailija-app/src/app/utilities/models/varda-user-access.model';
import { forkJoin } from 'rxjs';
import { extractCursor } from "../../../../utilities/helper-functions";
import { FormsModule } from '@angular/forms';
import { MatAutocompleteTrigger, MatAutocomplete, MatOption } from '@angular/material/autocomplete';
import { MatIconButton } from '@angular/material/button';
import { MatTooltip } from '@angular/material/tooltip';
import { MatIcon } from '@angular/material/icon';
import { VardaInputComponent } from '../../../../shared/components/varda-input/varda-input.component';
import { MatChipListbox, MatChipOption, MatChipRemove } from '@angular/material/chips';
import { MatCheckbox } from '@angular/material/checkbox';
import { VardaDatepickerComponent } from '../../../../shared/components/varda-datepicker/varda-datepicker.component';
import { VardaRadioButtonGroupComponent } from '../../../../shared/components/varda-radio-button-group/varda-radio-button-group.component';
import { VardaRadioButtonComponent } from '../../../../shared/components/varda-radio-button-group/varda-radio-button/varda-radio-button.component';
import { VardaResultInfoComponent } from '../varda-result-info/varda-result-info.component';
import { VardaResultLapsiComponent } from '../varda-result-lapsi/varda-result-lapsi.component';
import { AsyncPipe } from '@angular/common';

@Component({
    selector: 'app-varda-search-lapsi',
    templateUrl: './varda-search-lapsi.component.html',
    styleUrls: ['./varda-search-lapsi.component.css'],
    imports: [
        FormsModule,
        MatAutocompleteTrigger,
        MatAutocomplete,
        MatOption,
        MatIconButton,
        MatTooltip,
        MatIcon,
        VardaInputComponent,
        MatChipListbox,
        MatChipOption,
        MatChipRemove,
        MatCheckbox,
        VardaDatepickerComponent,
        VardaRadioButtonGroupComponent,
        VardaRadioButtonComponent,
        KoodistoValueDirective,
        VardaResultInfoComponent,
        VardaResultListComponent,
        VardaResultLapsiComponent,
        AsyncPipe,
        TranslatePipe,
        MarkdownTranslatePipe
    ]
})
export class VardaSearchLapsiComponent extends VardaSearchAbstractComponent implements OnInit {
  rajaus = {
    VAKASUHTEET: 'vakasuhteet',
    VAKAPAATOKSET: 'vakapaatokset',
    MAKSUTIEDOT: 'maksutiedot',
    NONE: null
  };

  voimassaolo = {
    ALKANUT: 'alkanut',
    PAATTYNYT: 'paattynyt',
    VOIMASSA: 'voimassa',
  };

  filterParams: {
    aktiiviset: boolean;
    rajaus: string;
    voimassaolo: string;
    alkamisPvm: DateTime;
    paattymisPvm: DateTime;
    maksunPeruste: CodeDTO;
    palveluseteli: boolean;
    jarjestamismuoto: CodeDTO;
    toimintamuoto: CodeDTO;
  } = {
    aktiiviset: true,
    rajaus: null,
    voimassaolo: null,
    alkamisPvm: DateTime.now(),
    paattymisPvm: DateTime.now(),
    maksunPeruste: null,
    palveluseteli: null,
    jarjestamismuoto: null,
    toimintamuoto: null
  };
  rajausPrevious = this.filterParams.rajaus;
  aktiivisetPrevious = this.filterParams.aktiiviset;

  maksunPerusteCodes: Array<CodeDTO> = [];
  jarjestamismuotoCodes: Array<CodeDTO> = [];
  toimintamuotoCodes: Array<CodeDTO> = [];

  private savedFilters: {
    jarjestamismuoto: CodeDTO | null;
    toimintamuoto: CodeDTO | null;
  } = {
    jarjestamismuoto: null,
    toimintamuoto: null
  };

  constructor(
    koodistoService: VardaKoodistoService,
    breakpointObserver: BreakpointObserver,
    translateService: TranslateService,
    koosteService: VardaKoosteApiService,
    authService: AuthService,
    vakajarjestajaService: VardaVakajarjestajaService,
    private dateService: VardaDateService,
  ) {
    super(koodistoService, breakpointObserver, translateService, koosteService, authService, vakajarjestajaService);
  }

  ngOnInit() {
    super.ngOnInit();
    this.toimipaikat = this.authService.getAuthorizedToimipaikat(this.katselijaToimipaikat, ViewAccess.lapsitiedot);
    this.filteredToimipaikkaOptions.next(this.toimipaikat);
    this.search();
    forkJoin([
      this.getKoodistoFromKoodistoService(this.koodistoEnum.maksunperuste),
      this.getKoodistoFromKoodistoService(this.koodistoEnum.jarjestamismuoto),
      this.getKoodistoFromKoodistoService(this.koodistoEnum.toimintamuoto)
    ]).subscribe((data: Array<KoodistoDTO>) => {
      this.maksunPerusteCodes = data[0].codes;
      this.jarjestamismuotoCodes = data[1].codes;
      this.toimintamuotoCodes = data[2].codes;
    });
  }

  search(paginatorParams?: PaginatorParams): void {
    const continueSearch = this.filter();
    if (!continueSearch) {
      return;
    }

    if (this.searchInput && !this.searchInput.valid) {
      return;
    }

    // Handle temporary filter clearing when using maksutiedot-rajaus
    if (this.isRajausMaksutiedot()) {
      this.isAllToimipaikatSelected = true;
      this.saveFilters2();
    } else {
      if (this.selectedToimipaikat.length > 0 && this.isAllToimipaikatSelected) {
        this.isAllToimipaikatSelected = false;
      }
      this.restoreFilters2();
    }

    if (!this.isAllToimipaikatSelected && this.selectedToimipaikat.length === 0) {
      return;
    }

    const searchParams: Record<string, unknown> = {};
    this.setPaginatorParams(searchParams, paginatorParams);

    const searchVal = this.searchValue;
    searchParams.search = searchVal ? searchVal : '';

    if (this.isFilters1Filled()) {
      searchParams.rajaus = this.filterParams.rajaus;
      searchParams.voimassaolo = this.filterParams.voimassaolo;
      searchParams.alkamis_pvm = this.dateService.luxonToVardaDate(this.filterParams.alkamisPvm);
      searchParams.paattymis_pvm = this.dateService.luxonToVardaDate(this.filterParams.paattymisPvm);

      if (this.filterParams.rajaus === this.rajaus.MAKSUTIEDOT) {
        if (this.filterParams.maksunPeruste) {
          searchParams.maksun_peruste = this.filterParams.maksunPeruste.code_value;
        }
        if (this.filterParams.palveluseteli !== null) {
          searchParams.palveluseteli = this.filterParams.palveluseteli;
        }
      }
    }

    if (this.isFilters3Filled()) {
      searchParams.aktiiviset = true;
      searchParams.alkamis_pvm = this.dateService.luxonToVardaDate(this.filterParams.alkamisPvm);
      searchParams.paattymis_pvm = this.dateService.luxonToVardaDate(this.filterParams.paattymisPvm);
    }

    if (this.filterParams.jarjestamismuoto) {
      searchParams.jarjestamismuoto = this.filterParams.jarjestamismuoto.code_value;
    }

    if (this.filterParams.toimintamuoto) {
      searchParams.toimintamuoto = this.filterParams.toimintamuoto.code_value;
    }

    if (!this.isAllToimipaikatSelected) {
      searchParams.toimipaikat = this.selectedToimipaikat.map(toimipaikka => toimipaikka.id).join(',');
    }

    this.updateFilterString();

    if (!paginatorParams && this.resultListComponent) {
      this.resultListComponent.resetResults();
    }

    this.koosteService.getLapsetForVakajarjestaja(this.selectedVakajarjestaja.id, searchParams).subscribe(response => {
      this.resultCount = response.count;
      this.nextCursor = extractCursor(response.next);
      this.prevCursor = extractCursor(response.previous);
      this.searchResults = response.results.map(lapsi => ({
          id: lapsi.lapsi_id,
          textPrimary: `${lapsi.sukunimi}, ${lapsi.etunimet}`,
          textSecondary: this.getSecondaryText(lapsi.paos_organisaatio_nimi) || this.getSecondaryText(lapsi.oma_organisaatio_nimi)
        }));
    });
  }

  filter(): boolean {
    if (this.rajausPrevious === this.rajaus.NONE && this.filterParams.rajaus !== this.rajaus.NONE) {
      // clear aktiiviset filter
      this.clearFilters3();
      // initialize rajaus filters
      this.fillFilters1();
    } else if (this.aktiivisetPrevious === false && this.filterParams.aktiiviset === true) {
      // clear rajaus filters
      this.clearFilters1();
      // initialize aktiiviset filter
      this.fillFilters3();
    }
    this.rajausPrevious = this.filterParams.rajaus;
    this.aktiivisetPrevious = this.filterParams.aktiiviset;

    if ((this.filterParams.rajaus !== this.rajaus.NONE && !this.isFilters1Filled()) ||
      (this.filterParams.aktiiviset === true && !this.isFilters3Filled())) {
      // rajaus or aktiiviset filters are in use but not all filters are valid, do not continue search
      return false;
    }

    return true;
  }

  isRajausMaksutiedot(): boolean {
    return this.filterParams.rajaus === this.rajaus.MAKSUTIEDOT;
  }

  isFiltersActive(): boolean {
    return this.filterParams.rajaus !== this.rajaus.NONE || this.filterParams.aktiiviset || this.isFilters2Filled();
  }

  fillFilters1() {
    this.filterParams.voimassaolo = this.voimassaolo.VOIMASSA;
    this.filterParams.alkamisPvm = DateTime.now();
    this.filterParams.paattymisPvm = DateTime.now();
  }

  fillFilters2() {}

  fillFilters3() {
    this.filterParams.alkamisPvm = DateTime.now();
    this.filterParams.paattymisPvm = DateTime.now();
  }

  clearFilters1() {
    this.filterParams.rajaus = this.rajaus.NONE;
    this.filterParams.voimassaolo = null;
    this.filterParams.alkamisPvm = null;
    this.filterParams.paattymisPvm = null;
    this.filterParams.maksunPeruste = null;
    this.filterParams.palveluseteli = null;
  }

  clearFilters2() {
    this.filterParams.jarjestamismuoto = null;
    this.filterParams.toimintamuoto = null;
    this.savedFilters.jarjestamismuoto = null;
    this.savedFilters.toimintamuoto = null;
  }

  clearFilters3() {
    this.filterParams.aktiiviset = false;
    this.filterParams.alkamisPvm = null;
    this.filterParams.paattymisPvm = null;
  }

  isFilters1Filled(): boolean {
    return this.filterParams.rajaus !== this.rajaus.NONE && this.filterParams.rajaus !== null &&
      this.filterParams.voimassaolo !== null && this.filterParams.alkamisPvm !== null &&
      this.filterParams.paattymisPvm !== null;
  }

  isFilters2Filled(): boolean {
    return this.filterParams.jarjestamismuoto !== null;
  }

  isFilters3Filled(): boolean {
    return this.filterParams.aktiiviset && this.filterParams.alkamisPvm !== null &&
      this.filterParams.paattymisPvm !== null;
  }

  updateFilterString() {
    const stringParams: Array<FilterStringParam> = [];

    if (this.isFilters1Filled()) {
      stringParams.push({ value: this.filterParams.rajaus, type: FilterStringType.TRANSLATED_STRING });
      stringParams.push({ value: this.filterParams.voimassaolo, type: FilterStringType.TRANSLATED_STRING, lowercase: true });

      this.addDateRangeFilterString(stringParams);

      if (this.filterParams.rajaus === this.rajaus.MAKSUTIEDOT) {
        stringParams.push({ value: this.getCodeUiString(this.filterParams.maksunPeruste), type: FilterStringType.RAW, lowercase: true });
        if (this.filterParams.palveluseteli !== null) {
          stringParams.push({ value: 'palveluseteli', type: FilterStringType.TRANSLATED_STRING, lowercase: true });
          stringParams.push({ value: ': ', type: FilterStringType.RAW, ignoreComma: true, ignoreSpace: true });
          stringParams.push({ value: this.filterParams.palveluseteli ? 'yes' : 'no',
            type: FilterStringType.TRANSLATED_STRING, lowercase: true, ignoreComma: true });
        }
      }
    }

    if (this.isFilters3Filled()) {
      stringParams.push({ value: this.i18n.katsele_tietoja_lapsi_active, type: FilterStringType.TRANSLATED_STRING,
        lowercase: true });

      this.addDateRangeFilterString(stringParams);
    }

    stringParams.push({ value: this.getCodeUiString(this.filterParams.jarjestamismuoto), type: FilterStringType.RAW, lowercase: true});
    stringParams.push({ value: this.getCodeUiString(this.filterParams.toimintamuoto), type: FilterStringType.RAW, lowercase: true});

    setTimeout(() => {
      this.filterString = this.getFilterString(stringParams);
    });
  }

  afterUserAccessInit() {
    if (!this.userAccess.lapsitiedot.katselija && this.userAccess.huoltajatiedot.katselija) {
      this.filterParams.rajaus = this.rajaus.MAKSUTIEDOT;
    }
  }

  private saveFilters2(): void {
    if (this.filterParams.jarjestamismuoto) {
      this.savedFilters.jarjestamismuoto = this.filterParams.jarjestamismuoto;
      this.filterParams.jarjestamismuoto = null;
    }
    if (this.filterParams.toimintamuoto) {
      this.savedFilters.toimintamuoto = this.filterParams.toimintamuoto;
      this.filterParams.toimintamuoto = null;
    }
  }

  private restoreFilters2(): void {
    if (this.savedFilters.jarjestamismuoto) {
      this.filterParams.jarjestamismuoto = this.savedFilters.jarjestamismuoto;
      this.savedFilters.jarjestamismuoto = null;
    }
    if (this.savedFilters.toimintamuoto) {
      this.filterParams.toimintamuoto = this.savedFilters.toimintamuoto;
      this.savedFilters.toimintamuoto = null;
    }
  }
}
