// The widgets of the start page that entries of the platform catalogue declare.

import type { CatalogWidgetInfo, CatalogWidgetList, Widget } from "../../api/types";

/** What the person's list says about a catalogue widget on the page; undefined for any other
 * widget, and while the list does not name it. */
export function catalogWidget(list: CatalogWidgetList | undefined, widget: Widget): CatalogWidgetInfo | undefined {
  if (widget.type !== "catalog") return undefined;
  return list?.items.find((i) => i.entry === widget.entry && i.widget_id === widget.widget_id);
}
