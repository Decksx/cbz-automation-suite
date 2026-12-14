// Renders a tool schema (design §8) as a native, labelled form (§11). It only
// collects values and shows refusals: every value is validated again on the
// server, which is the only authority on what runs. All text goes through h().
import { h } from "./h.js";

const GROUP_LEGENDS = {
  sanitizer: "Sanitizer options",
  resolver: "Series resolver options",
  decensor: "AI decensor options",
};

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
    if (param.ordered) return orderedChoice(param, value);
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

// An ordered choice (the watcher's Camelia stages) is a row of numbered
// selects, as in the Tk launcher: the list is read in stage order and ends at
// the first empty stage, so a later pick after a gap is not sent. Nothing
// picked reads as undefined, which drops the key and lets the server apply the
// schema default: an explicit empty list is a refusal, not "use the default"
// (M6b contract, ai_decensor_models). Repeats are sent as chosen; the server
// refuses them rather than the page quietly de-duplicating.
function orderedChoice(param, value) {
  const slots = param.max ?? param.choices.length;
  const selects = Array.from({ length: slots }, (_, i) => {
    const select = h("select", { id: `${fieldId(param.key)}-${i + 1}` },
      h("option", { value: "" }, "(none)"),
      param.choices.map((choice) => h("option", { value: choice }, choice)));
    select.value = (value || [])[i] ?? "";
    return select;
  });
  const fieldset = h("fieldset", { class: "field choices ordered", id: fieldId(param.key),
    "aria-describedby": described(param.key, true) },
  h("legend", {}, param.label),
  selects.map((select, i) => h("span", { class: "choice" },
    h("label", { for: select.id }, `Stage ${i + 1}`), select)),
  ...helpAndError(param.key, param.help || "Stages run in this order and stop at the first empty one."));
  function read() {
    const picked = [];
    for (const select of selects) {
      if (select.value === "") break;
      picked.push(select.value);
    }
    return picked.length ? picked : undefined;
  }
  return [fieldset, read];
}

// Builds the form for one schema. Throws on a parameter type it can't render,
// so the page reports an unusable tool instead of silently dropping a setting.
export function buildForm(schema, defaults) {
  const readers = new Map();
  const elements = new Map();
  const conditions = new Map();     // key -> its schema `when`, for settings that have one
  const loose = [];
  const groups = new Map();
  for (const param of schema.params) {
    const render = RENDERERS[param.type];
    if (!render) throw new Error(`setting "${param.key}" has a type this page can't show (${param.type})`);
    const [element, read] = render(param, defaults[param.key]);
    readers.set(param.key, read);
    elements.set(param.key, element);
    if (param.when) conditions.set(param.key, param.when);
    if (param.group) {
      if (!groups.has(param.group)) groups.set(param.group, []);
      groups.get(param.group).push(element);
    } else {
      loose.push(element);
    }
  }
  const groupSets = [...groups].map(([name, members]) =>
    [h("fieldset", { class: "group" }, h("legend", {}, GROUP_LEGENDS[name] || name), members), members]);
  const element = h("div", { class: "tool-fields" }, loose, groupSets.map(([set]) => set));

  // A setting with a `when` applies only while every named setting has that
  // value (Tk greys out the resolver and decensor options the same way). The
  // server refuses a value for a setting that doesn't apply, so an inactive
  // setting is hidden and left out of values(), never sent as a stale default.
  //
  // `path` holds only the settings on the current chain of conditions, never
  // the siblings already checked: two conditions can share a dependency (d
  // needs a and b, b needs a) without that being a cycle (codex-lead, #243).
  // A real cycle can never be satisfied, so it reads as inactive. The schema
  // loader checks condition names and value types but not cycles, so this
  // guard is what stops a cyclic schema recursing forever.
  function active(key, path = new Set()) {
    const when = conditions.get(key);
    if (!when) return true;
    if (path.has(key)) return false;
    const deeper = new Set(path).add(key);
    return Object.entries(when).every(([other, expected]) =>
      readers.has(other) && active(other, deeper) &&
      JSON.stringify(readers.get(other)()) === JSON.stringify(expected));
  }

  function refresh() {
    for (const key of conditions.keys()) elements.get(key).hidden = !active(key);
    for (const [set, members] of groupSets) set.hidden = members.every((member) => member.hidden);
  }
  // Browsers fire both events for checkboxes and selects; either alone would
  // do today. Both are kept so a control that only fires one still refreshes.
  element.addEventListener("change", refresh);
  element.addEventListener("input", refresh);
  refresh();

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
      first ??= control.matches("fieldset") ? control.querySelector("input, select") : control;
    }
    first?.focus();
    return unplaced;
  }

  // Only settings that apply, and only those with a value: a reader returns
  // undefined to mean "leave this key out" (an ordered choice with nothing picked).
  const values = () => Object.fromEntries([...readers]
    .filter(([key]) => active(key))
    .map(([key, read]) => [key, read()])
    .filter(([, value]) => value !== undefined));
  return { element, values, showErrors, clearErrors };
}
