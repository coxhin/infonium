import { SERVICE_RETRYING } from "./commonwords";
import { useWords } from "./words";

// What a list of the list column says while reading it again fails: why the service refused it,
// in the service's own words, or that the service does not answer and is being tried again.
export function Interruption({ refusal }: { refusal: string | undefined }) {
  const say = useWords();
  return <p className="status failed">{refusal ?? say(SERVICE_RETRYING)}</p>;
}
