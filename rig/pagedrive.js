// pagedrive.js: drive a helper's companion page in headless Chromium, as a player's phone or laptop would.
//   PLAYWRIGHT=<dir with node_modules/playwright> node rig/pagedrive.js URL [--phone] STEP...
// Steps (in order): click:LABEL  (the first button named LABEL)   row:TEXT:LABEL  (button LABEL in the row holding TEXT)
//   tap:TEXT  (the row holding TEXT itself: a move target)   game:TEXT  (a game in the host's list)   wait:MS   until:TEXT  (up to 20 s)   shot:FILE.png  (full page)
// Prints each step, the page's last toast and the text of the "Your room" card.
const path = require("path");
const pw = require(path.join(process.env.PLAYWRIGHT || "", "node_modules", "playwright"));

(async () => {
  const args = process.argv.slice(2);
  const url = args.shift();
  const phone = args[0] === "--phone" && args.shift();
  const browser = await pw.chromium.launch();
  const ctx = await browser.newContext(phone ? {viewport: {width: 390, height: 844}, deviceScaleFactor: 2, isMobile: true, hasTouch: true}
                                             : {viewport: {width: 1100, height: 900}});
  const page = await ctx.newPage();
  await page.goto(url);
  await page.waitForSelector("#me b", {timeout: 15000});
  const press = async (loc) => { if (phone) await loc.tap(); else await loc.click(); };
  for (const step of args) {
    const i = step.indexOf(":");
    const [kind, a, b] = i < 0 ? [step] : [step.slice(0, i), ...step.slice(i + 1).split(":")];
    console.log("step", step);
    if (kind === "click") await press(page.getByRole("button", {name: a, exact: true}).first());
    else if (kind === "row") await press(page.locator(".row", {hasText: a}).getByRole("button", {name: b, exact: true}).first());
    else if (kind === "game") await press(page.locator(".games button", {hasText: a}).first());
    else if (kind === "tap") await press(page.locator(".row.target", {hasText: a}).first());
    else if (kind === "wait") await page.waitForTimeout(Number(a));
    else if (kind === "until") await page.getByText(a).first().waitFor({timeout: 20000});
    else if (kind === "shot") await page.screenshot({path: a, fullPage: true});
    else throw new Error("unknown step " + step);
    if (["click", "row", "tap", "game"].includes(kind)) await page.waitForTimeout(1200);
  }
  const toast = await page.locator("#toast").isVisible() ? await page.locator("#toast").innerText() : "";
  if (toast) console.log("toast:", toast);
  const room = page.locator("section", {hasText: "Your room"});
  if (await room.count()) console.log("room:", (await room.first().innerText()).replace(/\s+/g, " ").slice(0, 600));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
