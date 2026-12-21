import { TestBed } from '@angular/core/testing';
import { AppComponent } from './app.component';
import { TranslateModule, TranslateService } from '@ngx-translate/core';
import { EMPTY } from 'rxjs';
import { LoadingHttpService } from 'varda-shared';
import { Router, provideRouter } from '@angular/router';
import { Component } from '@angular/core';
import { PublicHeaderComponent } from './components/public-header/public-header.component';

@Component({
    selector: 'app-public-header',
    template: ''
})
class MockPublicHeaderComponent {
}

describe('AppComponent', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [
        TranslateModule.forRoot(),
        AppComponent
      ],
      providers: [
        provideRouter([]),
        {
          provide: LoadingHttpService,
          useValue: { isLoading: () => { } }
        },
        {
          provide: Router,
          useValue: { events: EMPTY, navigate: () => { }, routerState: {} }
        },
        {
          provide: TranslateService,
          useValue: { use: () => { }, getBrowserLang: () => { }, setDefaultLang: () => { }, stream: () => EMPTY }
        },
      ]
    }).overrideComponent(AppComponent, {
      remove: { imports: [PublicHeaderComponent] },
      add: { imports: [MockPublicHeaderComponent] }
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });
});
