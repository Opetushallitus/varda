import { FormControl } from '@angular/forms';

import { VardaFormValidators } from './varda-form-validators';

describe('VardaFormValidators.validSSN', () => {

  const validate = (value: string) => VardaFormValidators.validSSN(new FormControl(value));
  const invalid = { invalidSSN: true };

  it('Should accept every separator and trim whitespace', () => {
    ['+', '-', 'U', 'V', 'W', 'X', 'Y', 'A', 'B', 'C', 'D', 'E', 'F'].forEach(sign =>
      expect(validate(`010594${sign}9032`)).toBeNull()
    );
    expect(validate(' 010594Y9032 ')).toBeNull();
  });

  it('Should reject invalid separators and check characters', () => {
    ['010594G9032', '010594Z9032', '010594Y903G', '010594Y903I', '010594Y903O', '010594Y903Q', '010594Y903Z']
      .forEach(value => expect(validate(value)).toEqual(invalid));
  });

  it('Should reject wrong length', () => {
    ['010594Y903', '010594Y90321', '10594Y9032'].forEach(value => expect(validate(value)).toEqual(invalid));
  });

  it('Should reject impossible days and months', () => {
    ['000594Y9032', '320594Y9032', '010094Y9032', '011394Y9032'].forEach(value => expect(validate(value)).toEqual(invalid));
  });

  it('Should reject lowercase, like the backend', () => {
    expect(validate('010594y9032')).toEqual(invalid);
  });

});
