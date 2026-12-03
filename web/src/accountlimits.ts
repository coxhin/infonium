// The limits the service holds accounts and invite codes to, as the pages say them and keep to
// them. Each follows the service's constant named beside it, and is changed with it.

// A name's characters (LEAST_NAME_CHARACTERS and MOST_NAME_CHARACTERS in
// src/infonium/accounts/account.py).
export const LEAST_NAME_CHARACTERS = 2;
export const MOST_NAME_CHARACTERS = 32;
// A password's characters (LEAST_PASSWORD_CHARACTERS and MOST_PASSWORD_CHARACTERS there).
export const LEAST_PASSWORD_CHARACTERS = 8;
export const MOST_PASSWORD_CHARACTERS = 256;
// The days a code is valid for, which the settings page makes every code for, and the characters
// of its note (DEFAULT_DAYS and NOTE_CHARACTERS in src/infonium/accounts/invite.py).
export const INVITE_DAYS = 7;
export const INVITE_NOTE_CHARACTERS = 200;
// How a code is written, as the field it is typed in shows: four groups of four letters or
// digits (CODE_LENGTH and GROUP_LENGTH there), apart by hyphens. A code is typed in no more
// characters than it is written in, spaces around it aside (WRITTEN_CODE_CHARACTERS there).
export const CODE_PLACEHOLDER = "XXXX-XXXX-XXXX-XXXX";
export const WRITTEN_CODE_CHARACTERS = CODE_PLACEHOLDER.length;
