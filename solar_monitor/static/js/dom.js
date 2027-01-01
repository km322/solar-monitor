/** DOM and SVG builders, the icon set, generated ids and pressed-button state. */

const SVG_NS = "http://www.w3.org/2000/svg";

export const $ = (id) => document.getElementById(id);

const isEmpty = (child) => child === null || child === undefined || child === false;

/**
 * An HTML element. attrs: text, className, listeners by their "on" name, else attributes. Attributes and children that are
 * null, undefined or false are left out. Text never becomes markup.
 */
export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (isEmpty(value)) continue;
    if (key === "text") node.textContent = value;
    else if (key === "className") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of [].concat(children)) {
    if (isEmpty(child)) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Replace a node's children, leaving out what el leaves out. */
export function setChildren(node, children) {
  node.replaceChildren(...children.filter((child) => !isEmpty(child)));
}

export function svgEl(tag, attrs = {}, children = []) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, value);
  }
  for (const child of children) node.append(child);
  return node;
}

export function svgText(attrs, text) {
  const node = svgEl("text", attrs);
  node.textContent = text;
  return node;
}

export const ICONS = {
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4",
  moon: "M20 14.5A8.3 8.3 0 1 1 9.5 4a6.6 6.6 0 0 0 10.5 10.5Z",
  sunset: "M3.5 19h17M7 19a5 5 0 0 1 10 0M12 4.5v6M9 7.5l3 3 3-3M4.6 13.6l1.4 1M19.4 13.6l-1.4 1",
  sunrise: "M3.5 19h17M7 19a5 5 0 0 1 10 0M12 4.5v6M9 7.5l3-3 3 3",
  partly: "M8 20.5a3.9 3.9 0 0 1-.5-7.8 5.2 5.2 0 0 1 10-1.4 4.6 4.6 0 0 1 .3 9.2ZM4.2 12.6a4.4 4.4 0 0 1 7-5.1M8 1.5v1.7M1.3 8.6H3M3 3.7l1.2 1.2M13 3.7l-1.2 1.2",
  cloud: "M7 18.5a4.5 4.5 0 0 1-.6-9 6 6 0 0 1 11.5 1.7A3.7 3.7 0 0 1 17.5 18.5Z",
  home: "M3.5 11 12 4l8.5 7M6 9.5V20h12V9.5M10 20v-5.5h4V20",
  panel: "M5 4h14l1.5 11h-17ZM9.6 4l-.6 11M14.4 4l.6 11M4.3 9.5h15.4M12 15v4.5M8 19.5h8",
  tower: "M12 2.5 7.5 21.5M12 2.5l4.5 19M5.5 7h13M7 12h10M8.9 7.2l6.2 4.6M15.1 7.2l-6.2 4.6M8 16.5h8M7.9 12.2l7.2 4.1M16.1 12.2l-7.2 4.1",
  bolt: "M13.5 2.5 5.5 13.5h6l-1 8 8-11h-6Z",
  check: "M5 12.5l4.5 4.5L19 7.5",
  dash: "M6.5 12h11",
  exclaim: "M12 6v7.5M12 17.6v.2",
  cross: "M7 7l10 10M17 7 7 17",
  question: "M9.2 9.2a2.9 2.9 0 1 1 4.1 2.6c-.8.4-1.3 1-1.3 1.9v.6M12 17.6v.2",
  down: "M12 5v13M6.5 12.5 12 18l5.5-5.5",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v6M12 7.6v.2",
  close: "M6 6l12 12M18 6 6 18",
  chevron: "M9.5 5.5 16 12l-6.5 6.5",
  lock: "M7.5 11V8a4.5 4.5 0 0 1 9 0v3M5.5 11h13v9.5h-13ZM12 14.5v2.5",
  wifiOff: "M2.5 8.8a14 14 0 0 1 6-3.1M13.5 5.4a14 14 0 0 1 8 3.4M5.5 12.3a9 9 0 0 1 4.3-2.3M16.6 10.6a9 9 0 0 1 1.9 1.7M8.8 15.6a4.5 4.5 0 0 1 6.4 0M12 19.2v.2M3.5 3.5l17 17",
  hourglass: "M7 3.5h10M7 20.5h10M8 3.5c0 4.5 8 5 8 8.5s-8 4-8 8.5M16 3.5c0 4.5-8 5-8 8.5s8 4 8 8.5",
  coins: "M5 7c0-1.7 3.1-3 7-3s7 1.3 7 3-3.1 3-7 3-7-1.3-7-3ZM5 7v5c0 1.7 3.1 3 7 3s7-1.3 7-3V7M5 12v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3.2 2",
  calendar: "M4 6.5h16V20H4ZM4 10.5h16M8.5 3.5v5M15.5 3.5v5M8 14.5l2.5 2.5 5-5",
  arrowRight: "M4.5 12h15M13.5 6l6 6-6 6",
  arrowLeft: "M19.5 12h-15M10.5 6l-6 6 6 6",
  thermo: "M10 4.5a2 2 0 0 1 4 0v9.3a4 4 0 1 1-4 0ZM12 10v6",
  piggy: "M5 11.5c0-3.3 3.1-5.5 7-5.5 1.4 0 2.7.3 3.8.8L19 5.5v3.4c.9.8 1.5 1.7 1.7 2.6H22v3.5h-1.6a6.5 6.5 0 0 1-2.4 2.7V20h-3v-1.6h-4V20H8v-2.6c-1.9-1.2-3-3.2-3-5.9ZM2.5 10.5c0 1.4 1 2.2 2.5 2.2M10 9h3.5",
  receipt: "M6 3.5h12v17l-2-1.4-2 1.4-2-1.4-2 1.4-2-1.4-2 1.4ZM9 8h6M9 11.5h6M9 15h3.5",
  chart: "M4 4v16h16M8.5 16.5v-4M12.5 16.5V8M16.5 16.5v-6.5",
  plus: "M12 5.5v13M5.5 12h13",
  pencil: "M4.5 19.5l1-4.5L16 4.5l3.5 3.5L9 18.5ZM13.5 7l3.5 3.5",
  undo: "M8.5 4.5 4 9l4.5 4.5M4 9h10a5.5 5.5 0 0 1 0 11H9",
  play: "M8 5v14l11-7Z",
  pause: "M8.5 5.5v13M15.5 5.5v13",
  refresh: "M19.5 12a7.5 7.5 0 1 1-2.4-5.5M19.5 4v4.5H15",
};

export function icon(name, cls = "icon") {
  const node = svgEl("svg", { viewBox: "0 0 24 24", class: cls, "aria-hidden": "true", focusable: "false" });
  node.append(svgEl("path", { d: ICONS[name] }));
  return node;
}

let lastId = 0;

/** An id for an SVG definition that nothing else on the page has. */
export const uid = (prefix) => `${prefix}${++lastId}`;

export function setPressed(groupId, isPressed) {
  for (const button of document.querySelectorAll(`#${groupId} button`)) button.setAttribute("aria-pressed", String(isPressed(button)));
}
