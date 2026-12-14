import { Component, inject } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { Drive } from './drive';
@Component({
  imports: [Drive],
  template: '<main id="main"><pv-drive [token]="params()?.get(\'token\') ?? \'\'"/></main>',
})
export class DrivePage {
  readonly params = toSignal(inject(ActivatedRoute).paramMap);
}
