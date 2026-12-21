import { ApplicationConfig, provideZoneChangeDetection } from '@angular/core';
import { provideRouter } from '@angular/router';
import { HTTP_INTERCEPTORS, provideHttpClient, withInterceptorsFromDi } from '@angular/common/http';
import { registerLocaleData } from '@angular/common';
import localeFi from '@angular/common/locales/fi';
import { provideAnimations } from '@angular/platform-browser/animations';
import { MAT_DATE_LOCALE } from '@angular/material/core';
import { MAT_LUXON_DATE_ADAPTER_OPTIONS, provideLuxonDateAdapter } from '@angular/material-luxon-adapter';
import { MAT_SNACK_BAR_DEFAULT_OPTIONS } from '@angular/material/snack-bar';
import { MAT_PAGINATOR_DEFAULT_OPTIONS, MatPaginatorIntl } from '@angular/material/paginator';
import { TranslateLoader, provideTranslateService } from '@ngx-translate/core';
import { HttpService, VardaDateService, VardaHttpInterceptor, VardaTranslateLoader } from 'varda-shared';
import { routes } from './app.routes';
import { VardaApiService } from './core/services/varda-api.service';
import { SnackbarTimers } from './core/services/varda-snackbar.service';
import { VardaMatPaginator } from './shared/components/varda-paginator/varda-paginator.class';

registerLocaleData(localeFi);

export const appConfig: ApplicationConfig = {
  providers: [
    provideZoneChangeDetection(),
    provideRouter(routes),
    provideHttpClient(withInterceptorsFromDi()),
    { provide: HTTP_INTERCEPTORS, useClass: VardaHttpInterceptor, multi: true },
    provideAnimations(),
    provideTranslateService({
      loader: {
        provide: TranslateLoader,
        useClass: VardaTranslateLoader,
        deps: [HttpService, VardaApiService]
      }
    }),

    // Material configuration (formerly SharedModule)
    provideLuxonDateAdapter({
      parse: {
        dateInput: VardaDateService.vardaDefaultDateFormat,
      },
      display: {
        dateInput: 'dd.MM.yyyy',
        monthYearLabel: 'LLLL yyyy',
        dateA11yLabel: 'DDDD',
        monthYearA11yLabel: 'LLLL yyyy',
      },
    }),
    { provide: MAT_DATE_LOCALE, useValue: 'fi-FI' },
    { provide: MAT_LUXON_DATE_ADAPTER_OPTIONS, useValue: { useUtc: true } },
    { provide: MAT_SNACK_BAR_DEFAULT_OPTIONS, useValue: { duration: SnackbarTimers.normal } },
    {
      provide: MAT_PAGINATOR_DEFAULT_OPTIONS, useValue: {
        pageSizeOptions: [10, 20, 50, 100],
        pageSize: 20,
        showFirstLastButtons: false
      }
    },
    { provide: MatPaginatorIntl, useClass: VardaMatPaginator }
  ]
};
