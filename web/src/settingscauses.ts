import type { SettingsGroup } from "./links";

// What the service's reasons say of a model that cannot be reached or gave no usable answer, or
// that is not offered, each as it stands in the service's wording, which a reader of any language
// is shown as it is (src/infonium/reasons.py and api.py, held to these by
// tests/test_web_settings_causes.py): the admin is told the model's endpoint by that name, and
// any other reader that the model gave no usable answer; a model chosen that infonium cannot
// reach, or does not offer, is named in the reason with the rest of these words around it.
const MODEL_CAUSES = [
  "the model's endpoint",
  "the model gave no usable answer",
  " cannot be reached now; infonium's log holds why",
  " is reached at GLM's endpoint with GLM's key, and INFONIUM_GLM_API_KEY is not set",
  "no model is offered by the name ",
];

// The group of the settings page that can change the cause a failure's reason names: the models
// group, where another model is chosen; none, for a cause the settings page cannot change.
export function causeGroup(reason: string): SettingsGroup | undefined {
  return MODEL_CAUSES.some((cause) => reason.includes(cause)) ? "models" : undefined;
}
