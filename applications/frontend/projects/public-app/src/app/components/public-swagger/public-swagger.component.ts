import { Component } from '@angular/core';
import { PublicIframeComponent } from '../public-iframe/public-iframe.component';

@Component({
    selector: 'app-public-swagger',
    templateUrl: './public-swagger.component.html',
    styleUrls: [],
    imports: [PublicIframeComponent]
})
export class PublicSwaggerComponent {
  constructor() { }
}
