/**
 * A stand-in for the browser with just enough of it to run the page's modules in Node: elements without a size, and
 * requests that wait until a test answers them. Import it before the page's modules, which look for their elements as
 * they load.
 */

class PageNode extends EventTarget {
  #attributes = new Map();
  #text = "";
  children = [];
  dataset = {};
  style = { setProperty() {} };
  classList = { add() {}, remove() {}, toggle() {} };
  hidden = false;
  open = false;
  clientWidth = 0;
  clientHeight = 0;

  get textContent() {
    return this.#text + this.children.map((child) => child.textContent).join("");
  }

  set textContent(text) {
    this.children = [];
    this.#text = String(text);
  }

  append(...nodes) {
    this.children.push(...nodes.map((node) => (node instanceof PageNode ? node : document.createTextNode(node))));
  }

  prepend(...nodes) {
    this.children.unshift(...nodes);
  }

  replaceChildren(...nodes) {
    this.textContent = "";
    this.append(...nodes);
  }

  setAttribute(name, value) {
    this.#attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.#attributes.get(name) ?? null;
  }

  removeAttribute(name) {
    this.#attributes.delete(name);
  }

  toggleAttribute(name, isOn) {
    if (isOn) this.setAttribute(name, "");
    else this.removeAttribute(name);
  }

  contains(node) {
    return node === this || this.children.some((child) => child.contains(node));
  }

  querySelector() {
    return null;
  }

  querySelectorAll() {
    return [];
  }

  focus() {
    document.activeElement = this;
  }

  /** A mouse click; clicks: which one it is of a double-click. */
  click(clicks = 1) {
    for (const type of ["pointerdown", "click"]) this.dispatchEvent(Object.assign(new Event(type), { detail: clicks }));
  }

  showModal() {
    this.open = true;
  }

  /** As in a browser, the close event comes later. */
  close() {
    this.open = false;
    setTimeout(() => this.dispatchEvent(new Event("close")));
  }
}

const byId = new Map();
const waiting = [];

Object.assign(globalThis, {
  Node: PageNode,
  window: Object.assign(new EventTarget(), { innerWidth: 1280, innerHeight: 800 }),
  location: { hash: "", assign() {}, reload() {} },
  requestAnimationFrame: (draw) => setTimeout(draw),
  document: Object.assign(new EventTarget(), {
    body: new PageNode(),
    hidden: false,
    activeElement: null,
    getElementById(id) {
      if (!byId.has(id)) byId.set(id, new PageNode());
      return byId.get(id);
    },
    createElement: () => new PageNode(),
    createElementNS: () => new PageNode(),
    createTextNode: (text) => Object.assign(new PageNode(), { textContent: text }),
    querySelector: () => null,
    querySelectorAll: () => [],
  }),
  fetch: (url) => new Promise((resolve, reject) => waiting.push({ url, resolve, reject })),
});

export const $ = (id) => document.getElementById(id);

/** The addresses that wait for an answer, oldest first. */
export const requested = () => waiting.map(({ url }) => url);

/** Take the request to this address that waits the longest; a test answers or fails it. */
export function request(url) {
  const index = waiting.findIndex((sent) => sent.url === url);
  if (index < 0) throw new Error(`No request to ${url} is waiting`);
  const [{ resolve, reject }] = waiting.splice(index, 1);
  return {
    answer: (body, { status = 200, version = "1" } = {}) =>
      resolve({ ok: status < 400, status, headers: new Headers({ "X-Dashboard-Version": version }), json: async () => body }),
    fail: () => reject(new TypeError("Failed to fetch")),
  };
}

/** Let the page do everything that is due, close events included. */
export const settle = () => new Promise((resolve) => setTimeout(resolve, 1));
