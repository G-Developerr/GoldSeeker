import { useEffect } from "react";

const RISE: Keyframe[] = [{ opacity: 0, transform: "translateY(18px)" }, { opacity: 1, transform: "none" }];

/** What a card draws (lines, bars, the boxes of the map) was drawn unseen when the page opened. Once more, now that
 * somebody looks. */
function draw(card: Element) {
  card.classList.add("replay");
  void (card as HTMLElement).offsetWidth; // the browser has to notice before it is taken away again
  card.classList.remove("replay");
}

/** Cards below the fold come in when the page brings them to the screen, not unseen while it opens (`.enter` in
 * globals.css does the ones that are on the screen at once). A card is always there: only its arrival is drawn, so
 * nothing stays hidden when a browser does not play it. */
export function useArrivals() {
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const waiting = new WeakSet<Element>();
    const seen = new IntersectionObserver((list) => {
      let n = 0;
      for (const { target, isIntersecting, boundingClientRect: r } of list) {
        if (!isIntersecting) {
          if (r.top > 0) waiting.add(target);
          continue;
        }
        seen.unobserve(target);
        // Coming back up is reading, not arriving.
        if (!waiting.has(target) || r.top <= 0) continue;
        draw(target);
        target.animate(RISE, { duration: 420, delay: Math.min(n++, 4) * 50, easing: "cubic-bezier(0.22, 1, 0.36, 1)", fill: "backwards" });
      }
    });
    const watch = (root: ParentNode) => root.querySelectorAll("main .enter").forEach((e) => seen.observe(e));
    watch(document);
    const added = new MutationObserver((list) => {
      for (const m of list) for (const node of m.addedNodes) {
        if (!(node instanceof Element) || !node.closest("main")) continue;
        if (node.matches(".enter")) seen.observe(node);
        node.querySelectorAll(".enter").forEach((e) => seen.observe(e));
      }
    });
    added.observe(document.body, { childList: true, subtree: true });
    return () => {
      added.disconnect();
      seen.disconnect();
    };
  }, []);
}
