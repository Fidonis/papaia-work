// The scale of data classes (papaia ADR 0031), lowest first. Every model request names the
// highest class of what it carries; the model gateway refuses a request above the class of
// its route (PK-CLASS-001). work-bff decides the class; the page only names it.

export const DATA_CLASSES = [
  "public",
  "internal",
  "partner_contact",
  "personal",
  "employee",
  "confidential",
  "special",
  "professional_secret",
] as const;

export type DataClass = (typeof DATA_CLASSES)[number];

export function isDataClass(value: unknown): value is DataClass {
  return typeof value === "string" && (DATA_CLASSES as readonly string[]).includes(value);
}

/** The rank on the scale; a value off the scale counts as the highest class. */
export function classRank(value: string): number {
  return isDataClass(value) ? DATA_CLASSES.indexOf(value) : DATA_CLASSES.length - 1;
}

/** The highest of the given classes, or null when none is given. */
export function highestClass(values: ReadonlyArray<string | null | undefined>): DataClass | null {
  const found = values.filter((value): value is string => typeof value === "string" && value !== "");
  if (found.length === 0) return null;
  return DATA_CLASSES[Math.max(...found.map(classRank))] ?? null;
}

/**
 * Whether a route of class `route` takes a request of class `dataClass`. Unknown on either side:
 * true, the gateway decides.
 */
export function routeTakes(route: string | null | undefined, dataClass: string | null | undefined): boolean {
  if (!route || !dataClass || !isDataClass(route)) return true;
  return classRank(dataClass) <= classRank(route);
}
