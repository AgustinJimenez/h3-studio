import { useEffect, useRef } from "react";

// "Jump to" requests from the side rail (Story → the timeline, Presets → the presets section) for the Video Studio
// editor. Kept in sessionStorage too, so a request made from another page is picked up once the editor has mounted.
export type StudioTarget = "timeline" | "presets";

const KEY = "studioFocus";
const EVENT = "studio-focus";

export function requestStudioFocus(target: StudioTarget) {
  try {
    sessionStorage.setItem(KEY, target);
  } catch {
    // only a convenience
  }
  window.dispatchEvent(new CustomEvent<StudioTarget>(EVENT, { detail: target }));
}

/** Calls `handler` for `target` requests, including one made before this component mounted. */
export function useStudioFocus(target: StudioTarget, handler: () => void) {
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    const take = () => {
      let pending: string | null = null;
      try {
        pending = sessionStorage.getItem(KEY);
      } catch {
        pending = null;
      }
      if (pending !== target) return;
      try {
        sessionStorage.removeItem(KEY);
      } catch {
        // ignore
      }
      // after this render, so the element is in the page
      setTimeout(() => latest.current(), 60);
    };
    take();
    window.addEventListener(EVENT, take);
    return () => window.removeEventListener(EVENT, take);
  }, [target]);
}
