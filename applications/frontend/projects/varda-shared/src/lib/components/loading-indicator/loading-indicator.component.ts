import { Component, Input } from '@angular/core';
import { NgClass } from '@angular/common';

@Component({
    selector: 'lib-loading-indicator',
    templateUrl: './loading-indicator.component.html',
    styleUrls: ['./loading-indicator.component.css'],
    imports: [NgClass]
})
export class LoadingIndicatorComponent {

  @Input() size: string;
  @Input() isStaticPositioned: boolean;

  constructor() { }
}
