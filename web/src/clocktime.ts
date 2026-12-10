export const SECONDS_IN_MINUTE = 60;

// A moment or a length of a recording, in minutes and seconds, as its lines and the status line
// show it.
export function clockTime(seconds: number): string {
  const whole = Math.floor(seconds);
  const minutes = Math.floor(whole / SECONDS_IN_MINUTE);
  return `${minutes}:${String(whole % SECONDS_IN_MINUTE).padStart(2, "0")}`;
}
