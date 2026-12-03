import { TestBed } from '@angular/core/testing';
import { AppComponent } from './app.component';
import { provideRouter } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { LoadingHttpService, LoginService } from 'varda-shared';
import { EMPTY, Observable, of } from 'rxjs';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Pipe, PipeTransform, Type } from '@angular/core';

const mockPipe = (name: string): Type<PipeTransform> => Pipe({name})(
  class MockPipe implements PipeTransform {
    transform() {}
  }
);

describe('AppComponent', () => {
  let loadingHttpService: LoadingHttpService;
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  let loadingHttpServiceSpy;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [
        AppComponent
      ],
      providers: [
        provideRouter([]),
        { provide: MatSnackBar, useValue: EMPTY },
        { provide: LoginService, useValue: { getCurrentUser: () => of(null), setUsername: () => { }, initBroadcastChannel: () => { } } },
        { provide: LoadingHttpService, useValue: { isLoading: () => { }, isLoadingWithDebounce: () => { } } },
        { provide: TranslateService, useValue: { use: () => { }, setDefaultLang: () => { }, getBrowserLang: () => { }, stream: () => EMPTY }
        }
      ]
    }).overrideComponent(AppComponent, {
      remove: { imports: [TranslatePipe] },
      add: { imports: [mockPipe('translate')] }
    }).compileComponents();

    loadingHttpService = TestBed.inject<LoadingHttpService>(LoadingHttpService);
    loadingHttpServiceSpy = spyOn(loadingHttpService, 'isLoading').and.returnValue(new Observable());
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.debugElement.componentInstance;
    expect(app).toBeTruthy();
  });
});
