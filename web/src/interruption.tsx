import { useWords, type Words } from "./words";

const RETRYING: Words = {
  zh: "连接不上服务，正在重试…",
  en: "Cannot reach the service. Trying again…",
};

// What a list of the list column says while reading it again fails: why the service refused it,
// in the service's own words, or that the service does not answer and is being tried again.
export function Interruption({ refusal }: { refusal: string | undefined }) {
  const say = useWords();
  return <p className="status failed">{refusal ?? say(RETRYING)}</p>;
}
