import { Injectable } from '@angular/core';
import { VardaFieldSet } from '../../utilities/models';
import { environment } from '../../../environments/environment';
import { sha256 } from 'js-sha256';
import { BehaviorSubject } from 'rxjs';
import { ModelNameEnum } from '../../utilities/models/enums/model-name.enum';
import { CONTAINS_HETU_REGEX, HETU_REGEX } from '../../utilities/constants';

interface FocusObject {
  type: ModelNameEnum;
  id: number;
}

@Injectable({
  providedIn: 'root'
})
export class VardaUtilityService {
  private focusObjectSubject = new BehaviorSubject<FocusObject>(null);

  constructor() { }

  deepcopyArray(fieldSetsSource: Array<VardaFieldSet>): Array<VardaFieldSet> {
    return JSON.parse(JSON.stringify(fieldSetsSource));
  }

  parseIdFromUrl(url: string): string {
    const urlParts = url.split('/');
    return urlParts[urlParts.length - 2];
  }

  splitHostname(hostname: string): string {
    const hostnameParts = hostname.split('.');
    const domain = hostnameParts[1];
    return domain;
  }

  getVirkailijaRaamitUrl(locationHostname: string): string {
    const domain = this.splitHostname(locationHostname);
    if (domain === 'opintopolku') {
      return `${environment.virkailijaOpintopolkuUrl}${environment.virkailijaRaamitScriptPath}`;
    } else if (domain === 'testiopintopolku' || locationHostname === 'localhost') {
      return `${environment.virkailijaTestiOpintopolkuUrl}${environment.virkailijaRaamitScriptPath}`;
    }

    return null;
  }

  getOpintopolkuUrl(locationHostname: string): string {
    const hostname = locationHostname;
    const domain = this.splitHostname(hostname);
    if (domain === 'opintopolku') {
      return `${environment.virkailijaOpintopolkuUrl}`;
    } else if (domain === 'testiopintopolku') {
      return `${environment.virkailijaTestiOpintopolkuUrl}`;
    } else {
      return null;
    }
  }

  parseSearchParams(url: string, searchParams: Record<string, string>): string {
    if (searchParams.search) {
      searchParams.search = this.hashHetu(searchParams.search);
    }

    url += '?';
    url += Object.keys(searchParams)
      .filter(key => searchParams[key] !== null && searchParams[key] !== undefined)
      .map(key => `${key}=${searchParams[key]}`)
      .join('&');

    return url;
  }

  hashHetu(rawHetu: string) {
    if (!rawHetu) {
      return rawHetu;
    }
    const hetu = rawHetu.trim().toUpperCase();
    // Backend audit log stores search params raw: also hash text containing a hetu, or a hetu missing its first or last character
    if (CONTAINS_HETU_REGEX.test(hetu) || [`0${hetu}`, `${hetu}0`].some(candidate => HETU_REGEX.test(candidate))) {
      return sha256(hetu);
    }
    return rawHetu;
  }

  sortByAlkamisPaattymisPvm(list: Array<{ alkamis_pvm?: string; paattymis_pvm?: string }>) {
    list.sort((a, b) => {
      const compareA = a.paattymis_pvm ? `${a.alkamis_pvm}-${a.paattymis_pvm}` : `X${a.alkamis_pvm}`;
      const compareB = b.paattymis_pvm ? `${b.alkamis_pvm}-${b.paattymis_pvm}` : `X${b.alkamis_pvm}`;
      return compareB.localeCompare(compareA);
    });
  }

  getFocusObjectSubject() {
    return this.focusObjectSubject;
  }

  setFocusObjectSubject(focusObject: FocusObject) {
    this.focusObjectSubject.next(focusObject);
  }
}
