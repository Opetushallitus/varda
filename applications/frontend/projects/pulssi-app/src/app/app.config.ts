import { ApplicationConfig, provideZoneChangeDetection } from '@angular/core';
import { provideRouter } from '@angular/router';
import { provideHttpClient, withInterceptorsFromDi } from '@angular/common/http';
import { registerLocaleData } from '@angular/common';
import localeFi from '@angular/common/locales/fi';
import { TranslateLoader, provideTranslateService } from '@ngx-translate/core';
import { HttpService, VardaTranslateLoader } from 'varda-shared';
import { ApiService } from './services/api.service';
import { routes } from './app.routes';

registerLocaleData(localeFi);

export const appConfig: ApplicationConfig = {
  providers: [
    provideZoneChangeDetection(),
    provideRouter(routes),
    provideHttpClient(withInterceptorsFromDi()),
    provideTranslateService({
      loader: {
        provide: TranslateLoader,
        useClass: VardaTranslateLoader,
        deps: [HttpService, ApiService]
      }
    })
  ]
};
