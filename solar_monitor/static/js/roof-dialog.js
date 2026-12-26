/** The roof editor's window: a question before something is lost, or what is in a roof file before it is used. */

import { $, el, icon, setChildren } from "./dom.js";
import { plural } from "./format.js";
import { decode, readRoof } from "./roof-csv.js";
import { settleAll } from "./roof-geometry.js";
import { serialsOf } from "./roof-layout.js";
import { drawRoof } from "./roof-map.js";
import { closeOnOutsideClick, verdictCard } from "./ui.js";

const dialog = $("roof-dialog");
const MAX_FILE_BYTES = 200_000;
/** The most problems that show: a file that is not a roof file can have one in every row. */
const MAX_PROBLEMS = 12;
const TEXT_PX = 9;

/** Open the window. actions: [label, what it does after closing the window] pairs; the last one stands out. */
function show(title, closeLabel, content, actions) {
  $("rd-title").textContent = title;
  const buttons = [[closeLabel, () => {}], ...actions].map(([label, action], index) =>
    el("button", {
      type: "button",
      className: index < actions.length ? "btn btn-quiet" : "btn",
      text: label,
      onclick: () => {
        dialog.close();
        action();
      },
    })
  );
  setChildren($("rd-body"), [...content, el("div", { className: "cd-foot rd-foot" }, buttons)]);
  if (!dialog.open) dialog.showModal();
}

export const ask = (title, text, closeLabel, label, action) => show(title, closeLabel, [el("p", { text })], [[label, action]]);

/** The text of a roof file; null when the app can't read it. */
export const readText = async (file) => (file.size > MAX_FILE_BYTES ? null : file.arrayBuffer().then(decode, () => null));

/**
 * Show what the app understood of a roof file's text. panels: the panels that can be in it, as {sn, number}; one that no
 * longer reports has no number. onUse(sections) takes the roof over; chooseAgain opens the file picker.
 */
export function previewFile(name, text, panels, onUse, chooseAgain) {
  const again = ["Choose another file", chooseAgain];
  if (text === null) {
    const help = "It has to be a CSV file. In the spreadsheet program, use Save as or Download and choose CSV.";
    show(name, "Close", [verdictCard("warn", "The app can't read this file", help)], [again]);
    return;
  }
  const read = readRoof(text, panels.map((panel) => panel.sn));
  const count = read.problems.length;
  const problems = (help) => [verdictCard("warn", `${count} ${plural(count, "thing", "things")} to fix`, help), problemList(read.problems)];
  if (!read.sections.length) {
    show(name, "Cancel", problems("Nothing in this file can be used yet."), [again]);
    return;
  }
  const sections = settleAll(read.sections);
  const found = new Set(serialsOf(sections));
  const left = panels.filter(({ sn, number }) => number && !found.has(sn)).length;
  const canvas = el("div", { className: "roof-map" });
  const numbers = new Map(panels.map((panel) => [panel.sn, panel.number]));
  show(
    name,
    "Cancel",
    [
      ...(count
        ? problems("Fix the file and choose it again, or use it as it is and place the missing panels by hand.")
        : [verdictCard("ok", "The app understood the whole file", `${found.size} ${plural(found.size, "panel", "panels")} in ${sections.length} ${plural(sections.length, "section", "sections")}.`)]),
      el("div", { className: "roof-scroll rd-roof" }, [canvas]),
      left ? el("p", { className: "cd-note", text: `${left} ${plural(left, "panel is", "panels are")} not in the file. You can place ${plural(left, "it", "them")} by hand.` }) : null,
      el("p", { className: "cd-note", text: "Nothing is saved until you press Save in the editor." }),
    ],
    [again, ["Use this file", () => onUse(sections)]]
  );
  drawRoof(canvas, sections, {
    width: canvas.parentNode.clientWidth,
    textPx: TEXT_PX,
    cell: ({ sn }) => el("span", { className: sn ? "rp-plain" : "rp-missing" }, [el("span", { className: "rp-text", text: sn ? (numbers.get(sn) ?? sn.slice(-4)) : "?" })]),
    name: (section) => el("strong", { text: section.name }),
  });
}

function problemList(problems) {
  const more = problems.length - MAX_PROBLEMS;
  return el("ul", { className: "rd-problems" }, [
    ...problems.slice(0, MAX_PROBLEMS).map(({ row, text }) => el("li", {}, [icon("exclaim"), el("span", {}, [el("strong", { text: `Row ${row}: ` }), text])])),
    more > 0 ? el("li", {}, [icon("exclaim"), `And ${more} more.`]) : null,
  ]);
}

export function init() {
  $("rd-close").addEventListener("click", () => dialog.close());
  closeOnOutsideClick(dialog);
}
