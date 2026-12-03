// The keys under which the browser keeps a choice of the device's own rather than the account's:
// a module that keeps one marks its key here as it loads. What the browser keeps under any other
// key of the app is the account's, and is forgotten as an account signs in or out (account.ts).
const deviceKeys = new Set<string>();

// The key, marked as one the device's own choice is kept under.
export function deviceKey(key: string): string {
  deviceKeys.add(key);
  return key;
}

export function isDeviceKey(key: string): boolean {
  return deviceKeys.has(key);
}
