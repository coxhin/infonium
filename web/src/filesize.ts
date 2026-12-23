import { FORMAT_LANGUAGES, type Words } from "./words";

// Use decimal file sizes in the preview and in the confirmation after a release.
function sizeIn(unit: string, divisor: number) {
  const options: Intl.NumberFormatOptions = { style: "unit", unit, maximumFractionDigits: 1 };
  const zh = new Intl.NumberFormat(FORMAT_LANGUAGES.zh, options);
  const en = new Intl.NumberFormat(FORMAT_LANGUAGES.en, options);
  return (bytes: number): Words => ({
    zh: zh.format(bytes / divisor),
    en: en.format(bytes / divisor),
  });
}

const inBytes = sizeIn("byte", 1);
const inKilobytes = sizeIn("kilobyte", 1000);
const inMegabytes = sizeIn("megabyte", 1000 ** 2);
const inGigabytes = sizeIn("gigabyte", 1000 ** 3);

export function fileSize(bytes: number): Words {
  if (bytes < 1000) return inBytes(bytes);
  if (bytes < 1000 ** 2) return inKilobytes(bytes);
  if (bytes < 1000 ** 3) return inMegabytes(bytes);
  return inGigabytes(bytes);
}
