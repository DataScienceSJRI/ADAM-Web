"use client";

import { useEffect, useState } from "react";

/** User ids with no menu for today or any later day. Re-read whenever `dependency` changes. */
export function useMenuGaps(dependency: unknown): Set<string> {
  const [noMenu, setNoMenu] = useState<Set<string>>(new Set());

  useEffect(() => {
    let cancelled = false;
    fetch("/api/users/menu-gaps")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { user_ids?: string[] } | null) => {
        if (!cancelled && data?.user_ids) setNoMenu(new Set(data.user_ids));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dependency]);

  return noMenu;
}
