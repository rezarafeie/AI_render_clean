import React from "react";
import { Sheet } from "../components/Sheet";
import { DirectAuth } from "./DirectAuth";
import type { AuthMode } from "./AuthContext";

/** Mobile authentication: the same one-field flow inside a bottom sheet, without leaving the page. */
export function AuthSheet({ mode, onMode, onDone }: { mode: AuthMode | null; onMode: (mode: AuthMode | null) => void; onDone: () => void }) {
  return <Sheet open={mode !== null} onClose={() => onMode(null)} label="ورود به ادیتور جی‌پی‌تی">
    {mode ? <DirectAuth onDone={onDone} autoFocus={false}/> : null}
  </Sheet>;
}
