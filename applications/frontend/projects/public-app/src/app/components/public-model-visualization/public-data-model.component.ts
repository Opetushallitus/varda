import { Component } from '@angular/core';
import { PublicIframeComponent } from '../public-iframe/public-iframe.component';

@Component({
    selector: 'app-public-data-model',
    templateUrl: './public-data-model.component.html',
    styleUrls: ['./public-data-model.component.css'],
    imports: [PublicIframeComponent]
})
export class PublicDataModelComponent {
  constructor() { }
}
