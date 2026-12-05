// Taking over children work-bff wrote into an element of the document (the rows of the module
// panel, a section of the specimen page): the front end renders its own children there through
// a portal, which React appends after the written ones.

import { useLayoutEffect, useState } from "react";

/**
 * The children work-bff wrote into `element` stay until `ready`; then they go in a layout
 * effect, before the browser paints, and only the front end's own children are left.
 */
export function useWrittenChildren(element: Element | null, ready: boolean): void {
  const [written] = useState(() => (element ? Array.from(element.childNodes) : []));
  useLayoutEffect(() => {
    if (ready) for (const node of written) node.remove();
  }, [ready, written]);
}
