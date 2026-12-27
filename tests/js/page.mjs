/**
 * A stand-in for the browser with just enough of it to run the page's modules in Node: elements without a size, and
 * requests that wait until a test answers them. Import it before the page's modules, which look for their elements as
 * they load.
 */

/** The real one, so that a test can stop the page's own clock. */
const later = globalThis.setTimeout;

class PageNode extends EventTarget {
  #attributes = new Map();
  #text = "";
  children = [];
  dataset = {};
  style = { setProperty() {} };
  classList = { add() {}, remove() {}, toggle() {} };
  hidden = false;
  open = false;
  value = "";
  clientWidth = 0;
  clientHeight = 0;

  constructor(tag = "") {
    super();
    this.tag = tag;
  }

  /** The first node in this one with this tag and this text in it. */
  find(tag, text = "") {
    const isIt = this.tag === tag && this.textContent.includes(text);
    return isIt ? this : this.children.map((child) => child.find(tag, text)).find(Boolean);
  }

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

  /** The motions the page starts, which only note their speed. */
  animate(frames, timing) {
    return { frames, timing, rate: 1, play() {}, pause() {}, updatePlaybackRate(rate) { this.rate = rate; } };
  }

  getAnimations() {
    return [];
  }

  /** Of a canvas: the charts measure their labels with it. */
  getContext() {
    return { measureText: (text) => ({ width: 9 * text.length }) };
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
    later(() => this.dispatchEvent(new Event("close")));
  }
}

const waiting = [];
const stored = new Map();

function newDocument() {
  const byId = new Map();
  return Object.assign(new EventTarget(), {
    body: new PageNode(),
    hidden: false,
    activeElement: null,
    getElementById(id) {
      if (!byId.has(id)) byId.set(id, new PageNode());
      return byId.get(id);
    },
    createElement: (tag) => new PageNode(tag),
    createElementNS: (namespace, tag) => new PageNode(tag),
    createTextNode: (text) => Object.assign(new PageNode(), { textContent: text }),
    querySelector: () => null,
    querySelectorAll: () => [],
  });
}

Object.assign(globalThis, {
  Node: PageNode,
  window: Object.assign(new EventTarget(), { innerWidth: 1280, innerHeight: 800 }),
  location: { hash: "", assign() {}, reload() {} },
  requestAnimationFrame: (draw) => later(draw),
  matchMedia: () => ({ matches: false }),
  IntersectionObserver: class { observe() {} },
  getComputedStyle: () => ({ fontFamily: "" }),
  localStorage: { getItem: () => null, setItem() {} },
  sessionStorage: {
    getItem: (key) => stored.get(key) ?? null,
    setItem: (key, value) => stored.set(key, value),
    removeItem: (key) => stored.delete(key),
  },
  document: newDocument(),
  fetch: (url, { body, signal } = {}) =>
    new Promise((resolve, reject) => {
      const sent = { url, body, resolve, reject };
      waiting.push(sent);
      signal?.addEventListener("abort", () => {
        if (waiting.includes(sent)) waiting.splice(waiting.indexOf(sent), 1);
        reject(signal.reason);
      });
    }),
});

export const $ = (id) => document.getElementById(id);

/** Start with an empty page, as the browser does when it loads one. The modules have to be loaded again too. */
export function clearPage() {
  globalThis.document = newDocument();
}

/** The addresses that wait for an answer, oldest first. */
export const requested = () => waiting.map(({ url }) => url);

/** Fail every request that still waits, so that a test starts without the last one's. */
export async function failAll() {
  while (waiting.length) request(waiting[0].url).fail();
  await settle();
}

/** Take the request to this address that waits the longest, with the body it sent; a test answers or fails it. */
export function request(url) {
  const index = waiting.findIndex((sent) => sent.url === url);
  if (index < 0) throw new Error(`No request to ${url} is waiting`);
  const [{ body: sent, resolve, reject }] = waiting.splice(index, 1);
  return {
    sent,
    answer: (body, { status = 200, version = "1" } = {}) =>
      resolve({ ok: status < 400, status, headers: new Headers({ "X-Dashboard-Version": version }), json: async () => body }),
    fail: () => reject(new TypeError("Failed to fetch")),
  };
}

/** Let the page do everything that is due, close events included. */
export const settle = () => new Promise((resolve) => later(resolve, 1));
