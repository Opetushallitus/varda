/* eslint-disable @typescript-eslint/no-unused-vars */
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Pipe, PipeTransform, Type } from '@angular/core';
import { AppComponent } from './app.component';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { AuthService } from './core/auth/auth.service';
import { EMPTY, Observable, of } from 'rxjs';
import { VardaApiService } from './core/services/varda-api.service';
import { CookieService } from 'ngx-cookie-service';
import { provideRouter } from '@angular/router';
import { LoadingHttpService, LoginService, VardaKoodistoService } from 'varda-shared';

const mockPipe = (name: string): Type<PipeTransform> => Pipe({name})(
  class MockPipe implements PipeTransform {
    transform() {}
  }
);

describe('AppComponent', () => {
  let component: AppComponent;
  let fixture: ComponentFixture<AppComponent>;

  let vardaAuthService: AuthService;
  let loadingHttpService;
  let translateService: TranslateService;

  let translateServiceUseSpy; let loadingHttpServiceSpy;

  beforeEach((() => {
    TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [
        provideRouter([]),
        { provide: CookieService, useValue: {} },
        { provide: VardaApiService, useValue: {} },
        { provide: LoginService, useValue: { getCurrentUser: () => of(null), setUsername: () => { }, initBroadcastChannel: () => { } } },
        {
          provide: TranslateService, useValue: {
            use: () => { }, getBrowserLang: () => { }, setDefaultLang: () => { }, stream: () => EMPTY
          }
        },
        { provide: LoadingHttpService, useValue: { isLoading: () => { }, isLoadingWithDebounce: () => { } } },
        { provide: VardaKoodistoService, useValue: { initKoodistot: () => { } } },
      ]
    }).overrideComponent(AppComponent, {
      remove: { imports: [TranslatePipe] },
      add: { imports: [mockPipe('translate')] }
    })
      .compileComponents();

    vardaAuthService = TestBed.inject<AuthService>(AuthService);
    loadingHttpService = TestBed.inject<LoadingHttpService>(LoadingHttpService);
    translateService = TestBed.inject<TranslateService>(TranslateService);

    translateServiceUseSpy = spyOn(translateService, 'use').and.returnValue(new Observable());
    loadingHttpServiceSpy = spyOn(loadingHttpService, 'isLoading').and.returnValue(new Observable());
  }));

  beforeEach(() => {
    fixture = TestBed.createComponent(AppComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create the app', () => {
    const app = fixture.debugElement.componentInstance;
    expect(app).toBeTruthy();
  });
});
