import {Component, EventEmitter, Input, OnInit, Output} from '@angular/core';
import { VirkailijaTranslations } from 'projects/virkailija-app/src/assets/i18n/virkailija-translations.enum';
import {Subject} from 'rxjs';
import { VardaDeleteButtonComponent } from '../varda-delete-button/varda-delete-button.component';
import { TranslatePipe } from '@ngx-translate/core';

@Component({
    selector: 'app-varda-prompt-modal',
    templateUrl: './varda-prompt-modal.component.html',
    styleUrls: ['./varda-prompt-modal.component.css'],
    imports: [VardaDeleteButtonComponent, TranslatePipe]
})
export class VardaPromptModalComponent implements OnInit {
  @Input() show$: Subject<boolean>;
  @Output() saveEvent = new EventEmitter(true);
  i18n = VirkailijaTranslations;
  showModal: boolean;

  constructor() { }

  ngOnInit() {
    this.showModal = false;
    this.show$.subscribe({
      next: isShow => this.showModal = isShow,
      error: err => console.log(err),
    });
  }

  saveAndHide() {
    this.saveEvent.emit();
    this.showModal = false;
  }
}
