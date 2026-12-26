/**
 * The small part of a browser that the roof editor and the replay use, so that their tests need no packages. It has no
 * layout: every box is empty and at the top left. Import it before the scripts under test.
 */

/** What a test sets and reads: whether a button is held down, the clock in milliseconds, and the server's answers. */
export const page = { isPressed: false, now: 0, answer: () => ({}) };

const frames = new Map();
const byId = new Map();

class FakeNode {
  children = [];
  listeners = [];
  attributes = {};
  parentNode = null;
  className = "";
  value = "";
  ownText = "";
  hidden = false;
  clientWidth = 800;
  style = { setProperty() {} };

  constructor(tag) {
    this.tag = tag;
  }

  get classList() {
    const names = new Set(this.className.split(" ").filter(Boolean));
    const change = (method) => (...values) => {
      for (const value of values) names[method](value);
      this.className = [...names].join(" ");
    };
    return { add: change("add"), remove: change("delete"), contains: (name) => names.has(name), toggle: (name, isOn) => change(isOn ? "add" : "delete")(name) };
  }

  get dataset() {
    return Object.fromEntries(Object.entries(this.attributes).filter(([name]) => name.startsWith("data-")).map(([name, value]) => [name.slice(5), value]));
  }

  get open() {
    return "open" in this.attributes;
  }

  get firstChild() {
    return this.children[0];
  }

  get textContent() {
    return this.ownText + this.children.map((child) => child.textContent).join("");
  }

  set textContent(text) {
    this.replaceChildren();
    this.ownText = String(text);
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === "value") this.value = String(value);
    if (name === "class") this.className = value;
  }

  removeAttribute(name) {
    delete this.attributes[name];
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  append(...nodes) {
    for (const node of nodes) {
      node.remove();
      node.parentNode = this;
      this.children.push(node);
    }
  }

  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((child) => child !== this);
    this.parentNode = null;
  }

  replaceChildren(...nodes) {
    for (const child of [...this.children]) child.remove();
    this.append(...nodes);
  }

  cloneNode() {
    return new FakeNode(this.tag);
  }

  matches(selectors) {
    return selectors.split(", ").some((selector) => {
      const [, tag, name, attribute, value] = selector.match(/^(\w+)?(?:\.([\w-]+))?(?:\[([\w-]+)(?:="(.*)")?\])?$/);
      return (!tag || tag === this.tag) && (!name || this.classList.contains(name)) && (!attribute || (attribute in this.attributes && (value ?? this.attributes[attribute]) === this.attributes[attribute]));
    });
  }

  closest(selectors) {
    return this.matches(selectors) ? this : (this.parentNode?.closest(selectors) ?? null);
  }

  querySelectorAll(selectors) {
    return this.children.flatMap((child) => [...(child.matches(selectors) ? [child] : []), ...child.querySelectorAll(selectors)]);
  }

  querySelector(selectors) {
    return this.querySelectorAll(selectors)[0] ?? null;
  }

  contains(node) {
    return node === this || (node?.parentNode ? this.contains(node.parentNode) : false);
  }

  addEventListener(type, handler, { capture = false } = {}) {
    this.listeners.push({ type, handler, capture });
  }

  removeEventListener(type, handler) {
    this.listeners = this.listeners.filter((listener) => listener.type !== type || listener.handler !== handler);
  }

  getBoundingClientRect() {
    return { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 };
  }

  focus() {
    document.activeElement = this;
  }

  showModal() {
    this.setAttribute("open", "");
  }

  close() {
    this.removeAttribute("open");
  }

  checkValidity() {
    return true;
  }

  scrollIntoView() {}
}

/** Send an event to a node, first down from the window to it and then up again. */
export function fire(node, type, members = {}) {
  let isStopped = false;
  const event = { type, target: node, preventDefault() {}, stopPropagation: () => (isStopped = true), ...members };
  const path = [node];
  while (path[0].parentNode) path.unshift(path[0].parentNode);
  path.unshift(window, document);
  for (const [nodes, capture] of [[path, true], [path.toReversed(), false]]) {
    for (const { listeners } of nodes) {
      for (const listener of listeners) if (listener.type === type && listener.capture === capture) listener.handler(event);
      if (isStopped) return;
    }
  }
}

/** Let a time pass, and then draw the next frame. */
export function nextFrame(milliseconds) {
  page.now += milliseconds;
  const due = [...frames.values()];
  frames.clear();
  for (const draw of due) draw(page.now);
}

/** Wait until what the page has asked for has been answered. */
export const settled = () => new Promise((resolve) => setTimeout(resolve, 5));

export const $ = (id) => document.getElementById(id);

let lastFrame = 0;
const document = Object.assign(new FakeNode("document"), {
  getElementById: (id) => byId.get(id) ?? byId.set(id, new FakeNode(id.endsWith("dialog") ? "dialog" : "div")).get(id),
  createElement: (tag) => new FakeNode(tag),
  createElementNS: (_, tag) => new FakeNode(tag),
  createTextNode: (text) => Object.assign(new FakeNode("#text"), { ownText: text }),
  querySelector: (selector) => (selector === ":active" ? page.isPressed || null : [...byId.values()].find((node) => node.matches(selector)) ?? null),
});
const window = Object.assign(new FakeNode("window"), { innerWidth: 1280, innerHeight: 800, scrolled: 0, scrollBy: (_, y) => (window.scrolled += y) });
document.body = document.activeElement = new FakeNode("body");
Object.assign(globalThis, {
  document,
  window,
  Node: FakeNode,
  CSS: { escape: (text) => text },
  requestAnimationFrame: (draw) => frames.set(++lastFrame, draw) && lastFrame,
  cancelAnimationFrame: (id) => frames.delete(id),
  fetch: async (url, options = {}) => {
    const { status = 200, ...body } = await page.answer(url, options.body && JSON.parse(options.body));
    return new Response(JSON.stringify(body), { status });
  },
});
performance.now = () => page.now;
