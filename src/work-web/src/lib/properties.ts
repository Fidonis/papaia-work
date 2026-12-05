// Custom properties the styles of a component read, for values that change continuously: a
// widget's place on the start page's grid and while it is dragged, a chart's tooltip at the
// pointer. They are set through the CSSOM (`style.setProperty`), which the Content Security
// Policy allows without 'unsafe-inline' for styles, unlike a style attribute in markup. What
// takes a few values is a class or a data attribute instead; colours, fonts and radii stay in
// the stylesheets, from the kit's tokens.

export type Properties = Readonly<Record<`--${string}`, string | number | null | undefined>>;

/** Sets each property on the element; null or undefined removes it. */
export function setProperties(element: HTMLElement | null, values: Properties): void {
  if (!element) return;
  for (const [name, value] of Object.entries(values)) {
    if (value === null || value === undefined) element.style.removeProperty(name);
    else element.style.setProperty(name, String(value));
  }
}

/** A ref callback that sets the properties on the element it is given. */
export function properties(values: Properties): (element: HTMLElement | null) => void {
  return (element) => setProperties(element, values);
}
