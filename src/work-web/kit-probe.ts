// Imports every export of @papaia/kit, so that scripts/kit-ts.sh type-checks all of the
// kit's sources with this front end's compiler settings. Not part of the build.
import * as kit from "@papaia/kit";

export type Kit = typeof kit;
