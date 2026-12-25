"use client";

import { useEffect, useState } from "react";

/** `noMenu`: users with no menu for today or any later day. `noGl`: users whose
 * upcoming menu has no GL worked out. Re-read whenever `dependency` changes. */
export function useMenuGaps(dependency: unknown): { noMenu: Set<string>; noGl: Set<string> } {
  const [gaps, setGaps] = useState(() => ({ noMenu: new Set<string>(), noGl: new Set<string>() }));

  useEffect(() => {
    let cancelled = false;
    fetch("/api/users/menu-gaps")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { user_ids?: string[]; no_gl_user_ids?: string[] } | null) => {
        if (!cancelled && data) {
          setGaps({ noMenu: new Set(data.user_ids ?? []), noGl: new Set(data.no_gl_user_ids ?? []) });
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dependency]);

  return gaps;
}
