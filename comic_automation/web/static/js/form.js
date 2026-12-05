// Renders a tool schema (design §8) as a native, labelled form (§11). It only
// collects values and shows refusals: every value is validated again on the
// server, which is the only authority on what runs. All text goes through h().
import { h } from "./h.js";

const GROUP_LEGENDS = { sanitizer: "Sanitizer options" };

// Server refusal codes (path_policy.py, launch_registry.py) in plain words. A
// code this table doesn't know is still shown, so a new refusal is never silent.
export function refusalText(code) {
  const [name, detail] = String(code).split(":", 2);
  const messages = {
    PATH_OUTSIDE_ROOTS: `This folder isn't inside a configured ${detail} folder.`,
    PATH_ROLE_EMPTY: `No ${detail} folders are configured in console.toml.`,
    PATH_MISSING: "This folder doesn't exist.",
    PATH_KIND: detail === "file" ? "This must be a file." : "This must be a folder.",
    PATH_NOT_ABSOLUTE: "Use a full path, starting with the drive letter.",
    PATH_INVALID: "This path isn't valid.",
    PATH_ALIAS: "Write the path exactly as Windows lists it, with no trailing dot or space.",
    PATH_REPARSE_REFUSED: "Links and junctions aren't allowed in this path.",
    PATH_INDETERMINATE: "This path couldn't be checked. Is the drive available?",
    INVALID_PARAMETERS: "This value isn't valid.",
  };
  return messages[name] || `This value was refused (${code}).`;
}

const fieldId = (key) => `tool-${key}`;

function described(key, help) {
  const ids = [`${fieldId(key)}-error`];
  if (help) ids.unshift(`${fieldId(key)}-help`);
  return ids.join(" ");
}

function helpAndError(key, help) {
  return [
    help ? h("small", { id: `${fieldId(key)}-help`, class: "field-help" }, help) : null,
    h("small", { id: `${fieldId(key)}-error`, class: "field-error", hidden: true }),
  ];
}

// One renderer per schema type. Each returns [element, read()] where read()
// gives the JSON value the server expects for that type.
const RENDERERS = {
  bool(param, value) {
    const input = h("input", { type: "checkbox", id: fieldId(param.key), "aria-describedby": described(param.key, param.help) });
    input.checked = value === true;
    return [h("div", { class: "field check" }, input, h("label", { for: fieldId(param.key) }, param.label),
      ...helpAndError(param.key, param.help)), () => input.checked];
  },
  choice(param, value) {
    const select = h("select", { id: fieldId(param.key), "aria-describedby": described(param.key, param.help) },
      param.choices.map((choice) => h("option", { value: choice }, choice)));
    select.value = value ?? param.choices[0];
    return [h("div", { class: "field" }, h("label", { for: fieldId(param.key) }, param.label), select,
      ...helpAndError(param.key, param.help)), () => select.value];
  },
  multi_choice(param, value) {
    const chosen = new Set(value || []);
    const boxes = param.choices.map((choice) => {
      const box = h("input", { type: "checkbox", id: `${fieldId(param.key)}-${choice}`, value: choice });
      box.checked = chosen.has(choice);
      return box;
    });
    const fieldset = h("fieldset", { class: "field choices", id: fieldId(param.key), "aria-describedby": described(param.key, param.help) },
      h("legend", {}, param.label),
      boxes.map((box) => h("span", { class: "choice" }, box, h("label", { for: box.id }, box.value))),
      ...helpAndError(param.key, param.help));
    // Schema order, never click order: the server compares sealed values exactly.
    return [fieldset, () => boxes.filter((box) => box.checked).map((box) => box.value)];
  },
  path(param, value) {
    const input = h("input", { type: "text", id: fieldId(param.key), autocomplete: "off", spellcheck: "false",
      "aria-describedby": described(param.key, param.help) });
    input.value = value ?? "";
    return [h("div", { class: "field wide" }, h("label", { for: fieldId(param.key) }, param.label), input,
      ...helpAndError(param.key, param.help)), () => input.value];
  },
  text(param, value) {
    const [element, read] = RENDERERS.path(param, value);
    if (param.max_len) element.querySelector("input").setAttribute("maxlength", param.max_len);
    return [element, read];
  },
  int(param, value) {
    const input = h("input", { type: "number", id: fieldId(param.key), step: param.type === "int" ? 1 : "any",
      min: param.min, max: param.max, "aria-describedby": described(param.key, param.help) });
    input.value = value ?? "";
    return [h("div", { class: "field" }, h("label", { for: fieldId(param.key) }, param.label), input,
      ...helpAndError(param.key, param.help)), () => (input.value === "" ? null : Number(input.value))];
  },
};
RENDERERS.number = RENDERERS.int;

// Builds the form for one schema. Throws on a parameter type it can't render,
// so the page reports an unusable tool instead of silently dropping a setting.
export function buildForm(schema, defaults) {
  const readers = new Map();
  const loose = [];
  const groups = new Map();
  for (const param of schema.params) {
    const render = RENDERERS[param.type];
    if (!render) throw new Error(`setting "${param.key}" has a type this page can't show (${param.type})`);
    const [element, read] = render(param, defaults[param.key]);
    readers.set(param.key, read);
    if (param.group) {
      if (!groups.has(param.group)) groups.set(param.group, []);
      groups.get(param.group).push(element);
    } else {
      loose.push(element);
    }
  }
  const element = h("div", { class: "tool-fields" }, loose,
    [...groups].map(([name, elements]) =>
      h("fieldset", { class: "group" }, h("legend", {}, GROUP_LEGENDS[name] || name), elements)));

  function clearErrors() {
    for (const error of element.querySelectorAll(".field-error")) {
      error.hidden = true;
      error.textContent = "";
    }
    for (const invalid of element.querySelectorAll("[aria-invalid]")) invalid.removeAttribute("aria-invalid");
  }

  // Puts each refusal beside its field. Returns the refusals that name no field
  // on this form, for the caller to show in its own notice.
  function showErrors(errors) {
    clearErrors();
    const unplaced = [];
    let first = null;
    for (const { key, code } of errors) {
      const error = element.querySelector(`#${CSS.escape(`${fieldId(key)}-error`)}`);
      if (!readers.has(key) || !error) {
        unplaced.push(refusalText(code));
        continue;
      }
      error.textContent = refusalText(code);
      error.hidden = false;
      const control = element.querySelector(`#${CSS.escape(fieldId(key))}`);
      control.setAttribute("aria-invalid", "true");
      first ??= control.matches("fieldset") ? control.querySelector("input") : control;
    }
    first?.focus();
    return unplaced;
  }

  const values = () => Object.fromEntries([...readers].map(([key, read]) => [key, read()]));
  return { element, values, showErrors, clearErrors };
}
