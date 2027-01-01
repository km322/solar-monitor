# Show the panels on your roof

The **Panels** screen draws your roof from above. At first the panels are in the order of their numbers, on one side of the roof. Once you save your own drawing, every panel is at its real place and north is up.

![The roof editor: panels are dragged to their places on the roof](images/roof-editor.webp)

Press **Edit** above the drawing, then arrange the roof by hand, read it from a file, or start with a file and finish by hand. Nothing changes until you press **Save**.

## By hand

Tap a panel or the roof. What you can do with it shows below the drawing.

1. Have a section for each side of the roof that has panels. **Add a section** adds one. Tap a section's roof or name to change its name, the direction it slopes down to, and its rows and columns.
2. Drag each panel to its place. With a finger, tap the panel first. Without dragging, tap the panel, press **Move** and tap its new place. Two panels swap their places.

You can save an unfinished roof and go on later. Its empty places are not kept.

## With a file

1. Press **Use a file**, then **Download the roof**, and open the file in any spreadsheet program.
2. Move the serial numbers until they look like your roof, and save the file as CSV.
3. Press **Use a file** again and choose it. The app shows the roof it understood, and what to fix in which row.

[roof-example.csv](roof-example.csv) is a finished example. The file does not keep where the sections are on the drawing, or the panels' numbers.

| In the file | Meaning |
|---|---|
| `Section`, `Garage` | Starts a side of the roof, with a name you choose. Begin with the main roof: the others are drawn around it, and you can move them later. |
| `Faces`, `South` | The direction the slope goes down towards: a word, letters such as `SW`, or degrees. |
| `Tilt`, `20` | How steep it is, in degrees. You can leave this row out. |
| `Panels`, `Portrait` | Upright panels. Write `Landscape` for panels on their side. |
| `Layout` | The rows below are the panels, as you see them from the ground in front of that side: the top row is the highest one. |

In the rows below `Layout`, write the last characters of each serial number, enough to be unique. An empty cell is a gap, and `half` moves the rest of the row by half a panel.

## The panels' numbers

Solar Monitor numbers the panels in the order it first saw them, which is rarely their order on the roof. In the editor you can change that:

- **Number in order** numbers the panels section by section, from the top left of each one. The button shows while they are in another order and nothing is chosen.
- To change a single panel, tap it and choose another **Number**. It swaps with the panel that has that number.

Every screen and email uses these numbers. When a microinverter is replaced, the new one gets the number of the old one.

## Which panel is where?

Every panel has a small box under it, the microinverter. Installers stick a label with each one's serial number on a paper map of the roof. If you don't have the map, ask your installer or SunStrong support for it. The app lists the same numbers under **Troubleshoot > Connection test > Show all panels**.

Without a map, place the panels as well as you can and swap them later.

## Who can change it

Anyone who can open the dashboard can also change the drawing. Turn on the [sign-in](settings.md#sign-in) if you don't want that.
