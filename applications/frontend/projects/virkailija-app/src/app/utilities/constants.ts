export const VIEW_INITIAL_COUNT = 5;
export const VIEW_MORE_COUNT = 10;
export const VIEW_LESS_COUNT = 10;

// eslint-disable-next-line max-len
export const EMAIL_REGEX = '^[_A-Za-z0-9-+!#$%&\'*/=?^`{|}~]+(\\.[_A-Za-z0-9-+!#$%&\'*/=?^`{|}~]+)*@[A-Za-z0-9][A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)*(\\.[A-Za-z]{2,})$';

const HETU_PATTERN = '\\d{6}[\\-+A-FU-Y]\\d{3}[0-9A-FHJ-NPR-Y]';
export const HETU_REGEX = new RegExp(`^${HETU_PATTERN}$`);
export const CONTAINS_HETU_REGEX = new RegExp(HETU_PATTERN);
