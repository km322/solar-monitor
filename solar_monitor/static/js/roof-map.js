/** Draws roof sections from above, north up: to scale, each with its ridge, its name and its panels. */

import { el, svgEl, svgText } from "./dom.js";
import { boundsOf, fontRoom, panelSize, roofSize, spotOffset, topRightCorner, turnOf } from "./roof-geometry.js";

/** Pixels per metre at most, and pixels around the drawing; the names go above and below. */
const MAX_SCALE = 64;
const SIDE_PX = 12;
const NAME_PX = 38;
const NAME_MIN_PX = 130;
/** The size in ems of a panel's number and value, and of those with a unit or note below. */
const TEXT = { width: 2.4, height: 2.1 };
const TALL_TEXT = { width: 2.5, height: 3.1 };
/** Below this, a badge or note on a panel would cover the value of the next one. */
const TALL_TEXT_PX = 22;
const MAX_TEXT_PX = 18;

const px = (value) => `${value.toFixed(2)}px`;

/** The pixels per metre at which the text on every panel has at least this size. */
const legibleScale = (sections, textPx) => textPx / Math.min(...sections.map((section) => fontRoom(section, TEXT)));

const fitScale = (sections, width, margin) => {
  const box = boundsOf(sections);
  return Math.min(MAX_SCALE, (width - 2 * SIDE_PX) / (box.east - box.west + 2 * margin));
};

/** Whether the drawing has to be wider than this for text of this size. */
export const isTight = (sections, width, textPx) => fitScale(sections, width, 0) < Math.min(MAX_SCALE, legibleScale(sections, textPx));

/**
 * Draw sections into a canvas element: a node for each section, then one for each name. The drawing fits the width
 * unless text on the panels would get smaller than textPx; then it is wider. margin: metres to leave around the roof.
 * cell(cell, section, isTall) and name(section) make the nodes for a place and a section's name. Returns the pixels per
 * metre and the way from the screen to the drawing.
 */
export function drawRoof(canvas, sections, { width, textPx, margin = 0, cell, name }) {
  const scale = Math.min(MAX_SCALE, Math.max(fitScale(sections, width, margin), legibleScale(sections, textPx)));
  const box = boundsOf(sections);
  const drawn = (box.east - box.west + 2 * margin) * scale + 2 * SIDE_PX;
  const full = Math.max(width, drawn);
  const left = (full - drawn) / 2 + SIDE_PX + (margin - box.west) * scale;
  const top = NAME_PX + (margin + box.north) * scale;
  canvas.style.width = px(full);
  canvas.style.height = px((box.north - box.south + 2 * margin) * scale + 2 * NAME_PX);
  canvas.replaceChildren(
    ...sections.map((section) => sectionNode(section, scale, left, top, cell)),
    ...sections.map((section) => nameNode(section, scale, left, top, full, name))
  );
  return {
    scale,
    toDrawing: (clientX, clientY) => {
      const origin = canvas.getBoundingClientRect();
      return { x: (clientX - origin.left - left) / scale, y: (origin.top + top - clientY) / scale };
    },
  };
}

function sectionNode(section, scale, left, top, cellNode) {
  const size = roofSize(section);
  const tallPx = scale * fontRoom(section, TALL_TEXT);
  const isTall = tallPx >= TALL_TEXT_PX;
  const corner = topRightCorner(section);
  const node = el("div", { className: `rm-section rm-${section.panels}${isTall ? " is-tall" : ""}` }, section.cells.map((cell) => {
    const place = cellNode(cell, section, isTall);
    placeOn(place, section, cell, scale);
    return place;
  }));
  node.style.cssText = `left:${px(left + section.x * scale)};top:${px(top - section.y * scale)};width:${px(size.width * scale)};height:${px(size.height * scale)}`;
  node.style.setProperty("--turn", `${turnOf(section)}deg`);
  node.style.setProperty("--text", px(Math.min(MAX_TEXT_PX, isTall ? tallPx : scale * fontRoom(section, TEXT))));
  node.style.setProperty("--badge-x", `${corner.x * 100}%`);
  node.style.setProperty("--badge-y", `${corner.y * 100}%`);
  return node;
}

/** Put a node on a spot of its section's grid. */
export function placeOn(node, section, spot, scale) {
  const size = panelSize(section);
  const { across, down } = spotOffset(section, spot);
  node.classList.add("rm-cell");
  node.style.setProperty("--x", px(across * scale));
  node.style.setProperty("--y", px(down * scale));
  node.style.setProperty("--w", px(size.width * scale));
  node.style.setProperty("--h", px(size.height * scale));
}

/** A section's name, on the side that the slope goes down to when that is north, else below. */
function nameNode(section, scale, left, top, width, makeName) {
  const box = boundsOf([section]);
  const isAbove = section.faces < 90 || section.faces > 270;
  const room = Math.max(NAME_MIN_PX, (box.east - box.west) * scale);
  const middle = left + ((box.west + box.east) / 2) * scale;
  const node = makeName(section);
  node.classList.add("rm-name", isAbove ? "is-above" : "is-below");
  node.style.left = px(Math.max(room / 2, Math.min(width - room / 2, middle)));
  node.style.top = px(top - (isAbove ? box.north : box.south) * scale);
  node.style.maxWidth = px(room);
  return node;
}

export function compass() {
  return svgEl("svg", { viewBox: "0 0 44 44", class: "compass", role: "img", "aria-label": "North is up" }, [
    svgEl("circle", { cx: 22, cy: 22, r: 20.5, class: "cp-ring" }),
    svgEl("path", { d: "M22 17 28 36 22 32.5 16 36Z", class: "cp-needle" }),
    svgText({ x: 22, y: 14.5, class: "cp-north" }, "N"),
  ]);
}
