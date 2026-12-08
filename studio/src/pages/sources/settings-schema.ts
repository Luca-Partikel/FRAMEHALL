import type { Provider } from "../../api/sources";
import { i18n } from "../../i18n";

type JsonSchema = Record<string, unknown>;

/** A setting Studio can show, read from the provider's JSON Schema. */
export type Setting =
  | { name: string; kind: "boolean" }
  | { name: string; kind: "integer"; minimum?: number; maximum?: number }
  | { name: string; kind: "text"; nullable: boolean }
  | { name: string; kind: "choice"; values: string[] }
  | { name: string; kind: "list"; items: "integer" | "string"; maxItems?: number };

/** Settings with a label and help text of their own; any other shows its name. */
const KNOWN = [
  "backend",
  "filmlist_url",
  "mediathekviewweb_url",
  "allow_local_network",
  "extra_ports",
  "channels",
  "refresh_interval_hours",
  "max_filmlist_size_mib",
  "max_filmlist_entries",
  "page_size",
  "max_file_size_mib",
  "max_height",
  "include_hidden",
  "max_depth",
  "max_entries",
] as const;
type KnownSetting = (typeof KNOWN)[number];

const KNOWN_VALUES = ["filmlist", "mediathekviewweb"] as const;
type KnownValue = (typeof KNOWN_VALUES)[number];

function isKnown(name: string): name is KnownSetting {
  return (KNOWN as readonly string[]).includes(name);
}

function isKnownValue(value: string): value is KnownValue {
  return (KNOWN_VALUES as readonly string[]).includes(value);
}

export function label(name: string): string {
  if (isKnown(name)) return i18n.t(`sources.settings.fields.${name}.label`);
  const words = name.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function help(name: string): string | undefined {
  return isKnown(name) ? i18n.t(`sources.settings.fields.${name}.help`) : undefined;
}

export function valueLabel(value: string): string {
  return isKnownValue(value) ? i18n.t(`sources.settings.values.${value}`) : value;
}

function isObject(value: unknown): value is JsonSchema {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The property with a `$ref` to `$defs` resolved and a nullable `anyOf` unwrapped. */
function resolve(
  schema: JsonSchema,
  property: JsonSchema,
): { property: JsonSchema; nullable: boolean } {
  const defs = isObject(schema.$defs) ? schema.$defs : {};
  const deref = (entry: JsonSchema): JsonSchema => {
    const ref = entry.$ref;
    if (typeof ref !== "string" || !ref.startsWith("#/$defs/")) return entry;
    const target = defs[ref.slice("#/$defs/".length)];
    const rest = Object.fromEntries(Object.entries(entry).filter(([key]) => key !== "$ref"));
    return isObject(target) ? { ...target, ...rest } : rest;
  };
  const resolved = deref(property);
  if (Array.isArray(resolved.anyOf)) {
    const branches = resolved.anyOf.filter(isObject);
    const nullable = branches.some((branch) => branch.type === "null");
    const other = branches.find((branch) => branch.type !== "null");
    return {
      property: other ? { ...deref(other), default: resolved.default } : resolved,
      nullable,
    };
  }
  return { property: resolved, nullable: false };
}

/**
 * The settings a form can show. Secrets (write-only or password fields), nested objects
 * and the private-copy country (changed in its own section) are left out: Core keeps a
 * left-out secret and Studio sends every other setting back as it is.
 */
export function settingsOf(provider: Provider): Setting[] {
  const schema = provider.config_schema;
  const properties = isObject(schema.properties) ? schema.properties : {};
  const settings: Setting[] = [];
  for (const [name, raw] of Object.entries(properties)) {
    if (!isObject(raw)) continue;
    if (provider.private_copy && name === "server_country") continue;
    if (name.startsWith("private_copy_")) continue;
    const { property, nullable } = resolve(schema, raw);
    if (property.writeOnly === true || property.format === "password") continue;
    if (Array.isArray(property.enum) && property.enum.every((v) => typeof v === "string")) {
      settings.push({ name, kind: "choice", values: property.enum });
    } else if (property.type === "boolean") {
      settings.push({ name, kind: "boolean" });
    } else if (property.type === "integer") {
      settings.push({
        name,
        kind: "integer",
        minimum: typeof property.minimum === "number" ? property.minimum : undefined,
        maximum: typeof property.maximum === "number" ? property.maximum : undefined,
      });
    } else if (property.type === "string") {
      settings.push({ name, kind: "text", nullable });
    } else if (
      property.type === "array" &&
      isObject(property.items) &&
      (property.items.type === "integer" || property.items.type === "string")
    ) {
      settings.push({
        name,
        kind: "list",
        items: property.items.type,
        maxItems: typeof property.maxItems === "number" ? property.maxItems : undefined,
      });
    }
  }
  return settings;
}

export function defaultOf(provider: Provider, name: string): unknown {
  const properties = isObject(provider.config_schema.properties)
    ? provider.config_schema.properties
    : {};
  const property = properties[name];
  return isObject(property) ? property.default : undefined;
}

export type Value = string | boolean;

export function initialValue(setting: Setting, current: unknown): Value {
  switch (setting.kind) {
    case "boolean":
      return current === true;
    case "list":
      return Array.isArray(current) ? current.map(String).join(", ") : "";
    default:
      return typeof current === "string" || typeof current === "number" ? String(current) : "";
  }
}

function splitList(text: string): string[] {
  return text
    .split(/[,\n]/)
    .map((part) => part.trim())
    .filter(Boolean);
}

/** The typed value Core expects, or `undefined` when the text is not valid. */
export function parse(setting: Setting, value: Value): unknown {
  switch (setting.kind) {
    case "boolean":
      return value === true;
    case "integer": {
      const text = String(value).trim();
      if (!/^-?\d+$/.test(text)) return undefined;
      const number = Number(text);
      if (setting.minimum !== undefined && number < setting.minimum) return undefined;
      if (setting.maximum !== undefined && number > setting.maximum) return undefined;
      return number;
    }
    case "text": {
      const text = String(value).trim();
      return text === "" && setting.nullable ? null : text;
    }
    case "choice":
      return String(value);
    case "list": {
      const parts = splitList(String(value));
      if (setting.maxItems !== undefined && parts.length > setting.maxItems) return undefined;
      if (setting.items === "string") return [...new Set(parts)];
      if (!parts.every((part) => /^\d+$/.test(part))) return undefined;
      return [...new Set(parts.map(Number))];
    }
  }
}

export function invalidText(setting: Setting): string {
  if (setting.kind === "integer") {
    if (setting.minimum !== undefined && setting.maximum !== undefined) {
      return i18n.t("sources.settings.between", { min: setting.minimum, max: setting.maximum });
    }
    return i18n.t("sources.settings.wholeNumber");
  }
  if (setting.kind === "list") {
    return setting.items === "integer"
      ? i18n.t("sources.settings.numberList", { max: setting.maxItems ?? 0 })
      : i18n.t("sources.settings.textList", { max: setting.maxItems ?? 0 });
  }
  return i18n.t("sources.settings.invalid");
}
