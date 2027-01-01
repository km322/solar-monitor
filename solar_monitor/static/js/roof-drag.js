/** Dragging in the roof editor with a mouse, pen or finger: when a drag starts and ends, and scrolling on the way. */

const START_PX = 6;
/** This close to an edge, and to one at the side, in pixels, a drag scrolls, by at most this much per frame. */
const EDGE_PX = 48;
const SIDE_EDGE_PX = 16;
const SCROLL_PX = 12;

/** How far to scroll for a pointer at `at`: negative near or before the low edge, positive near or past the high one. */
function push(at, low, high, edge = EDGE_PX) {
  const speed = (depth) => Math.min(1, depth / edge) * SCROLL_PX;
  if (at < low + edge) return -speed(low + edge - at);
  return at > high - edge ? speed(at - high + edge) : 0;
}

/**
 * Make things inside root draggable. pick(event) returns what a press would drag, or null: {onStart(), onMove(event),
 * onEnd(), onDrop(event)}; a drag that is stopped ends without a drop. scroller() is the element that scrolls sideways,
 * and view() the top and bottom of the part of the window that shows the roof. Returns a function that stops a drag
 * and says whether there was one.
 */
export function initDragging(root, pick, scroller, view) {
  let drag = null;

  /** Runs on every frame of a drag. It scrolls down or up only once the pointer has been away from the edges. */
  function step() {
    if (!drag || !drag.isMoving) return;
    const box = scroller().getBoundingClientRect();
    const { top, bottom } = view();
    if (drag.last.clientY < bottom) {
      const down = push(drag.last.clientY, top, bottom);
      drag.hasLeftEdge ||= down === 0;
      if (drag.hasLeftEdge) window.scrollBy(0, down);
      scroller().scrollBy(push(drag.last.clientX, box.left, box.right, SIDE_EDGE_PX), 0);
      drag.item.onMove(drag.last);
    }
    requestAnimationFrame(step);
  }

  function onMove(event) {
    if (event.pointerId !== drag.id) return;
    if (!event.buttons) {
      stop();
      return;
    }
    drag.last = event;
    if (!drag.isMoving) {
      if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < START_PX) return;
      drag.isMoving = true;
      drag.item.onStart();
      requestAnimationFrame(step);
    }
    drag.item.onMove(event);
  }

  function stop() {
    if (!drag) return false;
    const { item, isMoving } = drag;
    drag = null;
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    document.removeEventListener("pointercancel", onCancel);
    if (isMoving) item.onEnd();
    return isMoving;
  }

  /** The click that follows a drag must not choose anything. */
  function ignoreClick() {
    const ignore = (event) => event.stopPropagation();
    window.addEventListener("click", ignore, { capture: true });
    setTimeout(() => window.removeEventListener("click", ignore, { capture: true }));
  }

  /** The browser took the pointer over. A palm's touch beside a pen is another pointer, which changes nothing. */
  function onCancel(event) {
    if (event.pointerId === drag.id) stop();
  }

  function onUp(event) {
    if (event.pointerId !== drag.id) return;
    const { item } = drag;
    if (!stop()) return;
    ignoreClick();
    item.onDrop(event);
  }

  root.addEventListener("pointerdown", (event) => {
    if (drag || event.button !== 0) return;
    const item = pick(event);
    if (!item) return;
    drag = { item, id: event.pointerId, x: event.clientX, y: event.clientY, last: event, isMoving: false, hasLeftEdge: false };
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
    document.addEventListener("pointercancel", onCancel);
  });
  return stop;
}
