import { TestBed } from '@angular/core/testing';

import { VardaUtilityService } from './varda-utility.service';

describe('VardaUtilityService', () => {

  let vardaUtilityService: VardaUtilityService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [VardaUtilityService]
    });

    vardaUtilityService = TestBed.inject<VardaUtilityService>(VardaUtilityService);
  });

  it('Should parse entity-id from url', () => {
    const id = vardaUtilityService.parseIdFromUrl('https://varda-testing-456.rahtiapp.fi/api/v1/henkilot/3/');
    expect(id).toEqual('3');
  });

  it('Should hash hetus the same way as the backend', () => {
    // sha256('010594Y9032')
    const hashed = '4b5b2a81c5863026952b470c4ec9cec04464010dca969cabd51aba708f806c14';
    expect(vardaUtilityService.hashHetu('010594Y9032')).toEqual(hashed);
    expect(vardaUtilityService.hashHetu(' 010594y9032 ')).toEqual(hashed);
  });

  it('Should hash near-miss hetus and values containing a hetu', () => {
    ['10594Y9032', '010594b903', 'Virtanen 010594Y9032'].forEach(value =>
      expect(vardaUtilityService.hashHetu(value)).toMatch(/^[0-9a-f]{64}$/)
    );
  });

  it('Should return empty values as they are', () => {
    [null, undefined, ''].forEach(value => expect(vardaUtilityService.hashHetu(value)).toEqual(value));
  });

  it('Should not hash names, OIDs, ids or tunnisteet not including a hetu pattern', () => {
    ['Virtanen', '1.2.246.562.24.12345678901', '12345678', 'LAPSI-123456', '12345-678', 'ORG-202301-123', 'Päiväkoti 12345']
      .forEach(value => expect(vardaUtilityService.hashHetu(value)).toEqual(value));
  });

});
