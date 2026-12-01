// Drive the built web page in a real browser, as a phone: start it, generate a
// floor, read the map and the write-up, open a loot box, then go offline and do
// it again from the cache. Along the way, check it as a screen reader and a
// keyboard user meet it: axe-core finds nothing wrong, the maps say where they
// are told in words, and focus goes where the eye is sent.
//
//   python web/build_site.py _site
//   npm install playwright axe-core && npx playwright install chromium
//   node web/smoke_test.mjs _site [screenshot-dir]
//
// BROWSER_CHANNEL=msedge (or chrome) uses an installed browser instead of
// Playwright's own Chromium. Exits non-zero if anything fails.

import { createServer } from "node:http";
import { readFile, mkdir, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { createRequire } from "node:module";
import { extname, join, normalize, resolve } from "node:path";

const axePath = createRequire(import.meta.url).resolve("axe-core/axe.min.js");

let chromium;
try {
  ({ chromium } = await import("playwright"));
} catch {
  ({ chromium } = await import("playwright-core"));
}

const site = resolve(process.argv[2] || "_site");
const shots = process.argv[3] ? resolve(process.argv[3]) : null;
const TYPES = {
  ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
  ".css": "text/css", ".json": "application/json", ".py": "text/x-python",
  ".png": "image/png", ".svg": "image/svg+xml", ".webmanifest": "application/manifest+json",
};

// A static server for the folder, as GitHub Pages serves it.
const server = createServer(async (req, res) => {
  let path = decodeURIComponent(new URL(req.url, "http://x").pathname);
  if (path.endsWith("/")) path += "index.html";
  const file = normalize(join(site, path));
  if (!file.startsWith(site)) { res.writeHead(403).end(); return; }
  try {
    const body = await readFile(file);
    res.writeHead(200, { "Content-Type": TYPES[extname(file)] || "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const url = `http://127.0.0.1:${server.address().port}/`;

let failed = false;
function check(ok, what) {
  console.log(`${ok ? "  ok  " : "  FAIL"} ${what}`);
  if (!ok) failed = true;
}

const browser = await chromium.launch(
  process.env.BROWSER_CHANNEL ? { channel: process.env.BROWSER_CHANNEL } : {});
const context = await browser.newContext({
  viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
  permissions: ["clipboard-read", "clipboard-write"],      // for the loot tab's Copy
});
const page = await context.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
const shot = async (name) => {
  if (!shots) return;
  await mkdir(shots, { recursive: true });
  await page.screenshot({ path: join(shots, `${name}.png`) });
};

// Everything axe-core can find wrong with the page as it stands: a control
// with no name, text too faint to read, ARIA that says the wrong thing.
async function axeCheck(what) {
  if (!(await page.evaluate(() => "axe" in window))) await page.addScriptTag({ path: axePath });
  const found = await page.evaluate(async () =>
    (await window.axe.run(document, { resultTypes: ["violations"] })).violations.map((v) =>
      `${v.id} (${v.impact}, ${v.nodes.length}x, e.g. ${v.nodes[0].target.join(" ")})`));
  check(found.length === 0, `${what}: nothing axe-core flags${found.length ? " -- " + found.join("; ") : ""}`);
}
const said = () => page.$eval("#status", (s) => s.textContent);
const saying = (start) => page.waitForFunction(
  (w) => document.getElementById("status").textContent.startsWith(w), start, { timeout: 60_000 });
const saying2 = (id, start) => page.waitForFunction(
  ([i, w]) => document.getElementById(i).textContent.startsWith(w), [id, start], { timeout: 60_000 });
const focused = () => page.evaluate(() => {
  const el = document.activeElement;
  return { id: el.id, tag: el.tagName, text: el.textContent.trim() };
});
const generated = (words) => page.waitForFunction(
  (w) => document.getElementById("status").textContent.startsWith(w), words, { timeout: 60_000 });

try {
  await page.goto(url);
  await page.waitForSelector("#generate:not([disabled])", { timeout: 180_000 });
  check(true, "Python loaded and the page is ready");
  await shot("1-ready");
  await axeCheck("the page as it starts");

  await page.selectOption("#floor", "4");
  await page.selectOption("#size", "medium");
  await page.fill("#seed", "4242");
  await page.click("#generate");
  await generated("Floor 4, medium, seed 4242:");
  check(true, `generated Floor 4, medium, seed 4242, and said so in words ("${await said()}")`);
  const img = await page.$eval("#map-img", (i) => ({ hidden: i.hidden, w: i.naturalWidth, src: i.src, alt: i.alt }));
  check(!img.hidden && img.w > 0 && img.src.startsWith("blob:"), `the map is on show (${img.w}px wide)`);
  check(img.alt.includes('"Colored Lines"'), `the map says which section tells it in words ("${img.alt}")`);
  const inView = await page.$eval("#viewer", (v) => v.getBoundingClientRect().top < innerHeight);
  check(inView, "the page has scrolled the map into view");
  await page.waitForTimeout(800);            // let the smooth scroll finish
  await shot("2-map");
  await axeCheck("a floor with its map on show");

  await page.selectOption("#floor", "1");
  await page.click("#generate");
  await generated("Floor 1, medium, seed 4242:");
  const maps = await page.$$eval("#map-pick option", (o) => o.length);
  check(maps > 1 && await page.$eval("#map-pick", (p) => !p.hidden), `Floor 1 offers its ${maps} maps to pick from`);
  await page.selectOption("#map-pick", "1");
  await page.click("#zoom-in");
  await shot("2b-rooms");
  // A room map is told in words in its neighborhood's section; the button goes
  // there, focus and all.
  await page.click("#map-words");
  let at = await focused();
  check(at.tag === "H3" && at.text.startsWith("A. ")
        && await page.$eval("#tab-text", (t) => t.getAttribute("aria-selected") === "true"),
        `"Read this map as text" opens the write-up at neighborhood A ("${at.text}")`);
  const layout = await page.$eval("#writeup", (w) => {
    const h = [...w.querySelectorAll("h2")].find((x) => x.textContent === "Layout");
    const part = [];
    for (let el = h.nextElementSibling; el && el.tagName !== "H2"; el = el.nextElementSibling) part.push(el);
    const table = part.map((el) => el.querySelector("table")).find(Boolean);
    return { pre: part.some((el) => el.matches("pre") || el.querySelector("pre")),
             rows: table ? table.querySelectorAll("tbody th[scope=row]").length : 0,
             cols: table ? table.querySelectorAll("thead th[scope=col]").length : 0 };
  });
  check(!layout.pre && layout.rows === 2 && layout.cols === 3,
        `the layout is a table with its rows and columns named, not a drawing in characters (${JSON.stringify(layout)})`);

  // The tabs answer the keys a screen reader user expects of tabs.
  await page.focus("#tab-text");
  const keyed = [];
  for (const key of ["ArrowRight", "ArrowRight", "Home", "End", "ArrowLeft"]) {
    await page.keyboard.press(key);
    keyed.push((await focused()).id);
  }
  check(keyed.join() === "tab-loot,tab-edit,tab-map,tab-board,tab-campaign",
        `arrow keys, Home and End move along the tabs (${keyed.join(", ")})`);

  // Every option the desktop app has, shown for the floors it's for, and
  // reaching the floor generated.
  await page.click("#more summary");
  const optionsFor = async (f) => {
    await page.selectOption("#floor", f);
    return page.$$eval("[data-option]", (els) => els.filter((e) => !e.hidden).map((e) => e.dataset.option).join());
  };
  const optionsShown = {};
  for (const f of ["1", "9", "10", "11"]) optionsShown[f] = await optionsFor(f);
  check(optionsShown[1] === "days,crew,scaling,stairs" && optionsShown[9] === "days,crew,floor9"
        && optionsShown[10] === "floor10" && optionsShown[11] === "crew"
        && await page.$eval("#no-options", (p) => p.hidden)
        && await page.$eval("#crew", (c) => c.placeholder) === "as written, for Level 100",
        `each floor shows its own options (${JSON.stringify(optionsShown)})`);
  await page.selectOption("#floor", "1");
  await axeCheck("More options open, Floor 1's stairwell and boss controls on show");
  await page.selectOption("#floor", "9");
  await page.selectOption("#winner", "Bone Clan");
  await page.fill("#crew", "95");
  await page.click("#generate");
  await generated("Floor 9, medium, seed 4242:");
  check((await page.$eval("#writeup", (w) => w.textContent)).includes("Projected winner: Bone Clan."),
        "Floor 9's projected winner reaches the write-up");
  check((await page.$eval("#writeup", (w) => w.textContent)).includes("every level on it is 14 higher."),
        "the crew's level reaches the write-up");
  await page.selectOption("#winner", "");
  await page.fill("#crew", "");
  await page.selectOption("#floor", "10");
  await page.selectOption("#vehicle", "biological");
  await page.click("#generate");
  await generated("Floor 10, medium, seed 4242:");
  check((await page.$eval("#writeup", (w) => w.textContent)).includes("(biological)"),
        "Floor 10's vehicle reaches the write-up");
  await page.selectOption("#vehicle", "");
  await page.click("#more summary");

  await page.selectOption("#floor", "4");
  await page.click("#generate");
  await generated("Floor 4, medium, seed 4242:");

  await page.click("#tab-text");
  const writeup = await page.$eval("#writeup", (w) => ({
    h1: w.querySelector("h1")?.textContent || "", h2: w.querySelectorAll("h2").length,
    tables: w.querySelectorAll(".table-wrap table").length,
  }));
  check(writeup.h1.startsWith("Floor 4"), `the write-up is rendered ("${writeup.h1}")`);
  check(writeup.h2 > 10 && writeup.tables > 0, `${writeup.h2} sections, ${writeup.tables} tables, tables wrapped to scroll`);
  const jumps = await page.$$eval("#jump-list a", (a) => a.map((x) => x.textContent));
  check(jumps.length === writeup.h2, "every section is in the jump list");
  await page.click("#jump summary");
  await page.click("#jump-list a >> nth=3");
  at = await focused();
  check(at.tag === "H2" && at.text === jumps[3] && !(await page.$eval("#jump", (d) => d.open)),
        `a section picked from the list gets the focus ("${at.text}")`);
  await shot("3-writeup");
  await axeCheck("the write-up");

  await page.click("#tab-loot");
  const suggestions = await page.$$eval("#suggestions button", (b) => b.length);
  check(suggestions > 0, `${suggestions} boxes suggested by the floor`);
  await page.click("#suggestions button >> nth=0");
  at = await focused();
  check(at.id === "open" && (await said()).endsWith("Open is next."),
        `picking a box moves focus to Open and says what was picked ("${await said()}")`);
  await page.click("#open");
  const opened = await page.$$eval("#opened .box", (b) => b.length);
  check(opened === 1, "a box opens");
  await shot("4-loot");
  await axeCheck("the loot boxes, one opened");
  await page.emulateMedia({ colorScheme: "dark" });
  await axeCheck("the loot boxes in the dark theme");
  await page.click("#tab-text");
  await axeCheck("the write-up in the dark theme");
  await page.emulateMedia({ colorScheme: "light" });
  // Copy and Clear, as the desktop app's loot tab has.
  await page.click("#tab-loot");
  await page.click("#copy-boxes");
  await saying("Opened boxes copied");
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  check(copied.length > 20 && copied.includes("Box"), `Copy puts the boxes opened on the clipboard (${copied.length} characters)`);
  await page.click("#clear-boxes");
  check(await page.$$eval("#opened .box", (b) => b.length) === 0 && await page.$eval("#opened-tools", (t) => t.hidden)
        && (await focused()).id === "open", "Clear empties them, and focus goes back to Open");

  // Floor files: Save floor file downloads one, and Open draws it again.
  const keep = await mkdtemp(join(tmpdir(), "dccmapgen-smoke-"));
  await page.selectOption("#floor", "1");
  await page.fill("#seed", "4242");
  await page.click("#generate");
  await generated("Floor 1, medium, seed 4242:");
  const wrote = await page.$eval("#writeup", (w) => w.textContent);
  const [saved] = await Promise.all([page.waitForEvent("download"), page.click("#save-floor")]);
  const floorFile = join(keep, saved.suggestedFilename());
  await saved.saveAs(floorFile);
  check(saved.suggestedFilename() === "floor1_medium_seed4242.floor.json",
        `Save floor file downloads ${saved.suggestedFilename()}`);
  await page.selectOption("#floor", "3");
  await page.click("#generate");
  await generated("Floor 3, ");
  await page.setInputFiles("#floor-file", floorFile);
  await saying("Opened ");
  check(await page.$eval("#writeup", (w) => w.textContent) === wrote
        && await page.$eval("#floor", (f) => f.value) === "1",
        `Open a floor file draws it again ("${await said()}")`);

  // Save everything: the desktop app's Save output, as one zip of a folder: the
  // write-up, the floor file and every map as PNG.
  const mapCount = await page.$$eval("#map-pick option", (o) => o.length);
  const [all] = await Promise.all([page.waitForEvent("download", { timeout: 120_000 }), page.click("#save-all")]);
  const zipFile = join(keep, all.suggestedFilename());
  await all.saveAs(zipFile);
  const zipped = await readFile(zipFile);
  const entries = zipped.readUInt16LE(zipped.length - 22 + 10);
  const listed = zipped.toString("latin1");
  check(all.suggestedFilename() === "floor1_medium_seed4242.zip" && zipped.readUInt32LE(0) === 0x04034b50
        && entries === mapCount + 2 && listed.includes("floor1_medium_seed4242/floor1_medium_seed4242.floor.json")
        && listed.includes("floor1_medium_seed4242/floor1_medium_seed4242_room_A.png"),
        `Save everything downloads a zip of the write-up, the floor file and ${mapCount} maps (${entries} files)`);
  await page.click("#tab-map");
  const [png] = await Promise.all([page.waitForEvent("download"), page.click("#save-png")]);
  const pngFile = join(keep, png.suggestedFilename());
  await png.saveAs(pngFile);
  check(png.suggestedFilename() === "floor1_medium_seed4242.png"
        && (await readFile(pngFile)).subarray(1, 4).toString() === "PNG", "Save this map (PNG) downloads a PNG");

  // Re-roll rooms: from the write-up saved as Markdown, one neighborhood's rooms.
  await page.click("#tab-text");
  const [md] = await Promise.all([page.waitForEvent("download"), page.click("#save-md")]);
  const mdFile = join(keep, md.suggestedFilename());
  await md.saveAs(mdFile);
  await page.click("#reroll summary");
  await page.setInputFiles("#reroll-file", mdFile);
  await page.fill("#reroll-label", "b");
  await page.fill("#reroll-seed", "9");
  await page.click("#reroll-go");
  await saying("Rooms re-rolled for B.");
  const rolled = await page.evaluate(() => ({
    maps: [...document.querySelectorAll("#map-pick option")].map((o) => o.textContent),
    head: document.querySelector("#writeup h3")?.textContent || "",
    ways: /crossing (north|south|east|west) into [A-Z]\d/.test(document.getElementById("writeup").textContent),
    save: document.getElementById("save-floor").disabled,
  }));
  check(rolled.maps.join() === "Rooms - neighborhood B" && rolled.head.endsWith("Room Detail") && rolled.ways
        && rolled.save, `rooms re-roll with their crossings kept ("${await said()}")`);
  await axeCheck("re-rolled rooms, with the re-roll controls open");

  // A reload brings back what was on show: the rooms, then a floor.
  await page.reload();
  await page.waitForSelector("#generate:not([disabled])", { timeout: 180_000 });
  await saying("Back where you left off: rooms re-rolled for B.");
  check(await page.$$eval("#map-pick option", (o) => o.length) === 1
        && await page.$eval("#map-img", (i) => !i.hidden), "a reload brings back re-rolled rooms");
  await page.setInputFiles("#floor-file", floorFile);
  await saying("Opened ");
  await page.reload();
  await page.waitForSelector("#generate:not([disabled])", { timeout: 180_000 });
  await saying("Back where you left off: Floor 1, medium, seed 4242.");
  check(await page.$eval("#writeup", (w) => w.textContent) === wrote
        && !(await page.$eval("#save-floor", (b) => b.disabled)), "a reload brings back a floor");

  // The Edit tab: step down to a part, change it, rename it everywhere, undo.
  await page.selectOption("#floor", "5");
  await page.selectOption("#size", "medium");
  await page.fill("#seed", "4242");
  await page.click("#generate");
  await generated("Floor 5, medium, seed 4242:");
  await page.click("#tab-edit");
  const top = await page.$eval("#edit-title", (h) => h.textContent);
  check(top.startsWith("Floor 5 — Bubble") && await page.$eval("#edit-empty", (p) => p.hidden),
        `the Edit tab opens on the floor ("${top}")`);
  await page.click("#edit-parts button >> text=/^Quadrants/");
  await page.click("#edit-parts button >> text=/^Quadrant — Air/");
  await page.click("#edit-parts button >> text=/^Castle —/");
  const trail = await page.$$eval("#edit-trail li", (l) => l.map((x) => x.textContent));
  at = await focused();
  check(trail.length === 4 && at.id === "edit-title" && at.text.startsWith("Castle —"),
        `stepping into a part moves focus to its name (${trail.join(" › ")})`);
  const castleName = at.text.replace("Castle — ", "");
  const asked = [];
  page.once("dialog", (d) => { asked.push(d.message()); d.accept(); });
  await page.fill("#ef0", "Castle Mumbles");
  await page.press("#ef0", "Enter");              // Enter applies, as Apply does
  // How many other mentions is the floor's to say; the write-up shows none left.
  await saying2("edit-status", "Changed Name, and ");
  const edited = await page.$eval("#writeup", (w) => w.textContent);
  const renamed = await page.$eval("#edit-status", (s) => s.textContent);
  check(asked.length === 1 && asked[0].includes("Change it to \"Castle Mumbles\" there too?")
        && /^Changed Name, and \d+ other mentions?\. /.test(renamed)
        && edited.includes("Castle Mumbles") && !edited.includes(castleName)
        && (await page.$eval("#edit-title", (h) => h.textContent)) === "Castle — Castle Mumbles",
        `a rename asks to change the name everywhere, and the write-up and the editor show it ("${renamed}")`);
  await page.click("#edit-parts button >> text=/^Boss —/");
  await page.fill("#ef2", "lots");
  await page.click("#edit-apply");
  await saying2("edit-status", "Level should be a whole number");
  check(await page.$eval("#edit-status", (s) => s.classList.contains("error")), "a value of the wrong kind is refused");
  await axeCheck("the Edit tab, a boss's values on show");
  await page.click("#edit-undo");
  await saying2("edit-status", "Undone.");
  check((await page.$eval("#writeup", (w) => w.textContent)).includes(castleName)
        && await page.$eval("#edit-undo", (b) => b.disabled), "Undo puts the old name back");
  // An edit is kept for a reload.
  await page.click("#edit-trail button >> text=/^Castle —/");
  await page.fill("#ef0", "Keep of the Reload");
  await page.click("#edit-apply");
  await saying2("edit-status", "Changed Name");
  await page.reload();
  await page.waitForSelector("#generate:not([disabled])", { timeout: 180_000 });
  await saying("Back where you left off: Floor 5, medium, seed 4242.");
  check((await page.$eval("#writeup", (w) => w.textContent)).includes("Keep of the Reload"),
        "a reload brings back the floor as edited");

  // Tapping the map: a part tapped offers to edit it or to go to its map up
  // close; a drag pans and offers nothing; a mouse pointing names the part.
  const spot = (path, rim = 0.5) => page.evaluate(([p, rimAt]) => {
    const a = window.mapgenParts().find((x) => JSON.stringify(x.path) === p);
    const img = document.getElementById("map-img");
    const r = img.getBoundingClientRect();
    let x, y;
    if (a.shape === "circle") [x, y] = a.box;
    else if (a.shape === "rect") [x, y] = [a.box[0] + a.box[2] / 2, a.box[1] + a.box[3] / 2];
    else {
      const [cx, cy, r0, r1, a0, a1] = a.box;
      const t = ((a0 + (a1 - a0) * 0.25) * Math.PI) / 180;
      [x, y] = [cx + (r0 + (r1 - r0) * rimAt) * Math.cos(t), cy + (r0 + (r1 - r0) * rimAt) * Math.sin(t)];
    }
    return { x: r.left + (x / img.width) * r.width, y: r.top + (y / img.height) * r.height };
  }, [JSON.stringify(path), rim]);
  const menuSays = () => page.$eval("#map-menu", (m) => (m.hidden ? "" : m.innerText.replace(/\s*\n\s*/g, " | ")));
  await page.click("#tab-map");
  await page.waitForTimeout(800);
  let tap = await spot(["quadrants", 2], 0.93);
  await page.touchscreen.tap(tap.x, tap.y);
  check((await menuSays()).startsWith("Quadrant — Sea | Edit"), `a quadrant's slice tapped opens its menu ("${await menuSays()}")`);
  await axeCheck("the map's menu open");
  await page.keyboard.press("Escape");
  check(await menuSays() === "", "Escape puts the menu away");

  await page.selectOption("#floor", "1");
  await page.selectOption("#size", "medium");
  await page.fill("#seed", "4242");
  await page.click("#generate");
  await generated("Floor 1, medium, seed 4242:");
  await page.click("#tab-map");
  await page.waitForTimeout(800);
  tap = await spot(["neighborhoods", 1]);
  await page.touchscreen.tap(tap.x, tap.y);
  check(/^Neighborhood B — .+ \| Edit \| Open Rooms - neighborhood B$/.test(await menuSays()),
        `a neighborhood tapped offers its rooms ("${await menuSays()}")`);
  await page.click("#menu-closer");
  await page.waitForTimeout(800);
  check(await page.$eval("#map-pick", (p) => p.selectedOptions[0].textContent) === "Rooms - neighborhood B",
        "and goes to them");
  // A drag pans, and opens nothing.
  tap = await spot(["neighborhoods", 1, "rooms", 2]);
  await page.mouse.move(tap.x, tap.y);
  await page.mouse.down();
  await page.mouse.move(tap.x + 40, tap.y + 30, { steps: 5 });
  await page.mouse.up();
  check(await menuSays() === "", "a drag pans and opens no menu");
  await page.click("#zoom-fit");
  await page.waitForTimeout(300);
  tap = await spot(["neighborhoods", 1, "rooms", 2]);
  await page.mouse.move(tap.x, tap.y);
  const tip = await page.$eval("#map-tip", (t) => (t.hidden ? "" : t.textContent));
  check(tip.startsWith("Room B3"), `pointing names the part ("${tip}")`);
  await page.touchscreen.tap(tap.x, tap.y);
  const roomMenu = await menuSays();
  await page.click("#menu-edit");
  at = await focused();
  check(roomMenu === "Room B3 | Edit | Back to the main map" && at.id === "edit-title" && at.text === "Room B3"
        && await page.$eval("#tab-edit", (t) => t.getAttribute("aria-selected") === "true"),
        `a room tapped opens in the Edit tab ("${roomMenu}")`);
  await page.click("#tab-map");
  await page.waitForTimeout(800);
  const outlined = await page.evaluate(async () =>
    (await (await fetch(document.getElementById("map-img").src)).text()).includes('stroke="#e67e22"'));
  check(outlined, "the room being edited is outlined on its map");
  tap = await spot(["neighborhoods", 1, "rooms", 2]);
  await page.touchscreen.tap(tap.x, tap.y);
  await page.click("#menu-main");
  await page.waitForTimeout(800);
  check(await page.$eval("#map-pick", (p) => p.value) === "0", "Back to the main map goes back");

  // Zooming keeps the map where you point: the wheel zooms about the pointer,
  // + and - about the middle, Fit puts the whole map in the box, and a drag
  // moves the map as far as the pointer moved.
  const view = await page.$eval("#viewer", (v) => { const r = v.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; });
  const mapAt = (x, y) => page.evaluate(([px, py]) => {
    const img = document.getElementById("map-img");
    const r = img.getBoundingClientRect();
    return [((px - r.left) / r.width) * img.width, ((py - r.top) / r.height) * img.height, r.width / img.width];
  }, [x, y]);
  const pointer = [view[0] + view[2] * 0.3, view[1] + view[3] * 0.4];
  await page.mouse.move(...pointer);
  const wheel0 = await mapAt(...pointer);
  // A quick turn of the wheel zooms by as far as it turned (a fixed small
  // step per event barely moved it), about the pointer.
  for (let k = 0; k < 3; k++) await page.mouse.wheel(0, -300);
  await page.waitForTimeout(300);
  const wheel1 = await mapAt(...pointer);
  check(wheel1[2] > wheel0[2] * 1.6 && Math.hypot(wheel1[0] - wheel0[0], wheel1[1] - wheel0[1]) < 2,
        `the wheel zooms in where the pointer is (x${(wheel1[2] / wheel0[2]).toFixed(2)}, the map under it `
        + `moved ${Math.hypot(wheel1[0] - wheel0[0], wheel1[1] - wheel0[1]).toFixed(1)})`);
  // The middle of the map's box, measured afresh: clicking a button can
  // scroll the page, and the box with it.
  const middleNow = () => page.$eval("#viewer", (v) => {
    const r = v.getBoundingClientRect();
    return [r.left + r.width / 2, r.top + r.height / 2];
  });
  const plus0 = await mapAt(...await middleNow());
  await page.click("#zoom-in");
  await page.waitForTimeout(300);            // the zoom lands on the next frame
  const middle = await middleNow();
  const plus1 = await mapAt(...middle);
  check(Math.hypot(plus1[0] - plus0[0], plus1[1] - plus0[1]) < 2 && plus1[2] > plus0[2], "+ zooms about the middle");
  const left0 = await page.$eval("#map-img", (i) => i.getBoundingClientRect().left);
  await page.mouse.move(...middle);
  await page.mouse.down();
  await page.mouse.move(middle[0] + 120, middle[1] + 40, { steps: 8 });
  await page.mouse.up();
  const moved = (await page.$eval("#map-img", (i) => i.getBoundingClientRect().left)) - left0;
  check(Math.abs(moved - 120) < 1 && await menuSays() === "", `a drag moves the map with the pointer (${moved.toFixed(1)} px)`);
  await page.click("#zoom-fit");
  await page.waitForTimeout(300);
  const fitted = await page.evaluate(() => {
    const v = document.getElementById("viewer").getBoundingClientRect();
    const r = document.getElementById("map-img").getBoundingClientRect();
    return { across: Math.abs((r.left - v.left) - (v.right - r.right)), top: r.top - v.top,
             inside: r.left >= v.left - 1 && r.right <= v.right + 1 && r.bottom <= v.bottom + 1 };
  });
  check(fitted.across < 2 && fitted.top < 3 && fitted.inside, `Fit shows the whole map, centred, at the top (${JSON.stringify(fitted)})`);
  // A drag that starts in the blank around the map moves it too.
  const blank = await page.evaluate(() => {
    const v = document.getElementById("viewer").getBoundingClientRect();
    const r = document.getElementById("map-img").getBoundingClientRect();
    return v.bottom - r.bottom > 30 ? [v.left + v.width / 2, (r.bottom + v.bottom) / 2]
      : [(v.left + r.left) / 2, v.top + v.height / 2];
  });
  const at0 = await page.$eval("#map-img", (i) => [i.getBoundingClientRect().left, i.getBoundingClientRect().top]);
  await page.mouse.move(...blank);
  await page.mouse.down();
  await page.mouse.move(blank[0] + 60, blank[1] - 50, { steps: 8 });
  await page.mouse.up();
  const at1 = await page.$eval("#map-img", (i) => [i.getBoundingClientRect().left, i.getBoundingClientRect().top]);
  check(Math.abs(at1[0] - at0[0] - 60) < 1 && Math.abs(at1[1] - at0[1] + 50) < 1,
        `a drag from the blank around the map moves it (${(at1[0] - at0[0]).toFixed(1)}, ${(at1[1] - at0[1]).toFixed(1)})`);

  // Campaign and Leaderboard, the desktop app's tabs: a campaign carries its
  // groups from floor to floor, takes the DM's changes, is kept for a reload,
  // and saves as the file the desktop app reads.
  const sayingIn = (id, part) => page.waitForFunction(
    ([i, w]) => document.getElementById(i).textContent.includes(w), [id, part], { timeout: 60_000 });
  await page.click("#tab-campaign");
  check(await page.$eval("#camp-groups", (c) => c.hidden) && await page.$eval("#camp-save", (b) => b.disabled),
        "the Campaign tab starts with no campaign open");
  await axeCheck("the Campaign tab, no campaign open");
  await page.click("#camp-new");
  await sayingIn("camp-status", "Started campaign.json.");
  await page.selectOption("#floor", "1");
  await page.fill("#seed", "1");
  await page.click("#generate");
  await generated("Floor 1, medium, seed 1:");
  await page.selectOption("#floor", "4");
  await page.fill("#seed", "2");
  await page.click("#generate");
  await generated("Floor 4, medium, seed 2:");
  check((await said()).includes("carried in from the campaign"), `a floor carries the campaign's groups in ("${await said()}")`);
  await page.click("#tab-campaign");
  const groups = await page.$$eval("#camp-teams button", (b) => b.length);
  await page.click("#camp-teams button >> nth=0");
  at = await focused();
  check(groups >= 2 && at.id === "camp-sel", `${groups} groups listed; picking one moves focus to its name ("${at.text}")`);
  await page.fill("#camp-standing", "us");
  await page.click("#camp-form button[type=submit]");
  await sayingIn("camp-edit-status", "the players' own group");
  check((await page.$eval("#camp-teams button[aria-current=true]", (b) => b.textContent)).includes("us ·"),
        "a group's standing changes to us");
  await page.click("#camp-add summary");
  await page.fill("#ca-name", "The Smoke Testers");
  await page.click("#camp-add-form button[type=submit]");
  await sayingIn("camp-add-status", "Added The Smoke Testers");
  check(await page.$$eval("#camp-teams button", (b) => b.length) === groups + 1, "a group met at the table is added");
  await axeCheck("the Campaign tab, a group picked and one added");
  await page.click("#tab-board");
  const ranked = await page.$$eval("#board-list button", (b) => b.length);
  await page.click("#board-list button >> nth=0");
  await page.fill("#board-rank", "3");
  await page.click("#board-apply");
  await sayingIn("board-status", ": rank 3, x");
  page.once("dialog", (d) => d.accept());
  await page.click("#board-kill");
  await sayingIn("board-status", "is dead, on floor 4");
  check(ranked >= 10 && await page.$eval("#board-kill", (b) => b.disabled) && !(await page.$eval("#board-revive", (b) => b.disabled)),
        `the leaderboard lists ${ranked}, and a crawler is re-ranked and killed`);
  await page.click("#board-revive");
  await sayingIn("board-status", "is alive again");
  await axeCheck("the Leaderboard tab, a crawler picked");
  await page.click("#tab-campaign");
  const [campFile] = await Promise.all([page.waitForEvent("download"), page.click("#camp-save")]);
  const campPath = join(keep, campFile.suggestedFilename());
  await campFile.saveAs(campPath);
  const camp = JSON.parse(await readFile(campPath, "utf8"));
  check(campFile.suggestedFilename() === "campaign.json" && camp.version === 1
        && camp.teams.some((t) => t.name === "The Smoke Testers") && camp.teams.some((t) => t.disposition === "us")
        && camp.leaderboard.length >= 10, "Save campaign file downloads the campaign, changes and all");
  await page.reload();
  await page.waitForSelector("#generate:not([disabled])", { timeout: 180_000 });
  check((await page.$eval("#camp-info", (p) => p.textContent)).startsWith("campaign.json:")
        && await page.$$eval("#camp-teams button", (b) => b.length) === groups + 1, "a reload brings the campaign back");
  page.once("dialog", (d) => d.accept());
  await page.click("#tab-campaign");
  await page.click("#camp-close");
  await sayingIn("camp-status", "Campaign closed");
  check(await page.$eval("#camp-groups", (c) => c.hidden), "Close puts the campaign away");

  // A bad seed is reported, not crashed on.
  await page.fill("#seed", "abc");
  await page.click("#generate");
  await page.waitForSelector("#status.error", { timeout: 10_000 });
  check(true, "a bad seed is reported");

  // Installed and offline: the service worker controls a reload, and the page
  // still starts and generates with the network gone.
  await page.reload();
  await page.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller,
    null, { timeout: 30_000 });
  await page.waitForSelector("#generate:not([disabled])", { timeout: 180_000 });
  await context.setOffline(true);
  await page.reload();
  await page.waitForSelector("#generate:not([disabled])", { timeout: 60_000 });
  await page.selectOption("#floor", "9");
  await page.fill("#seed", "11");
  await page.click("#generate");
  await generated("Floor 9, medium, seed 11:");
  check(true, "offline, it still starts and generates");
  await shot("5-offline");

  check(errors.length === 0, `no errors in the page${errors.length ? ": " + errors.join(" | ") : ""}`);
} catch (e) {
  check(false, e.message.split("\n")[0]);
  await shot("failure");
} finally {
  await browser.close();
  server.close();
}
process.exit(failed ? 1 : 0);
