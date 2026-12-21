import { TestBed, waitForAsync } from '@angular/core/testing';
import { AppComponent } from './app.component';
import { TranslateModule, TranslateService } from '@ngx-translate/core';
import { LoadingHttpService } from 'varda-shared';
import { Router, provideRouter } from '@angular/router';
import { EMPTY } from 'rxjs';
import { Component } from '@angular/core';
import { HeaderComponent } from './components/header/header.component';

@Component({
    selector: 'app-header',
    template: ''
})
class MockHeaderComponent {
}

describe('AppComponent', () => {
  beforeEach(waitForAsync(() => {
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
      remove: { imports: [HeaderComponent] },
      add: { imports: [MockHeaderComponent] }
    }).compileComponents();
  }));

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });
});
