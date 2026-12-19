import { expect, test } from "./helpers";

test("first visit shows all projects and editable examples; continue enters the editor", async ({ page }) => {
  await page.goto("/v6/");
  const welcome = page.locator("#welcome");
  await expect(welcome).toBeVisible();
  await expect(welcome.locator("h1")).toHaveText("What do you want to build?");
  await expect(welcome.locator("[data-project]")).toHaveCount(3);
  await expect(welcome.locator(".welcome-project.current")).toHaveCount(1);
  await welcome.locator("[data-example]").first().click();
  await expect(welcome.locator("textarea")).toHaveValue("Create an RC low-pass filter and simulate its frequency response.");
  await welcome.locator(".welcome-continue").click();
  await expect(welcome).toBeHidden();
  await expect(page.locator('[data-ws="sch"] canvas')).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("netloom.welcome.seen"))).toBe("1");
  await page.locator("#brand").click();
  await expect(welcome).toBeVisible(); // explicit reopen still works after the first visit
});

test("a welcome project card opens that project", async ({ page }) => {
  await page.goto("/v6/?welcome=1");
  const home: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const welcome = page.locator("#welcome");
  await expect(welcome.locator("[data-project]")).toHaveCount(3);
  try {
    await welcome.locator("[data-project]", { hasText: "other_board" }).click();
    await expect(page.locator("#project")).toHaveText("other_board");
    await expect(welcome).toBeHidden();
    await expect(page.locator('[data-ws="sch"] canvas')).toBeVisible();
  } finally {
    await page.request.post("/api/v1/project/open", { data: { path: home } });
  }
});

test("the welcome keeps keys away from the editor, and Esc closes it", async ({ page }) => {
  await page.goto("/v6/?welcome=1&view=sch");
  const welcome = page.locator("#welcome");
  await expect(welcome.locator("[data-project]")).toHaveCount(3);
  await page.keyboard.press("w");
  await expect(page.locator('[data-ws="sch"] [data-tool="wire"]')).not.toHaveClass(/sel/);
  await page.keyboard.press("Escape");
  await expect(welcome).toBeHidden();
  await page.keyboard.press("w"); // with the welcome gone the same key reaches the editor
  await expect(page.locator('[data-ws="sch"] [data-tool="wire"]')).toHaveClass(/sel/);
});

test("an example starts a real chat without leaving the welcome flow", async ({ page }) => {
  await page.goto("/v6/?welcome=1");
  const welcome = page.locator("#welcome");
  await welcome.locator("[data-example]", { hasText: "Design review" }).click();
  const prompt = "Review this schematic for ERC issues and explain what to fix.";
  await expect(welcome.locator("textarea")).toHaveValue(prompt);
  await welcome.locator(".welcome-form button[type=submit]").click();
  await expect(welcome).toBeHidden();
  await expect(page.locator("#chat")).toBeVisible();
  await expect(page.locator("#chat .ch-msg.me", { hasText: prompt })).toHaveCount(1); // earlier chat tests leave their own messages
});

test("with a project open the welcome offers a new-project target; declining keeps prompt and target", async ({ page }) => {
  await page.goto("/v6/?welcome=1");
  const welcome = page.locator("#welcome");
  const target = welcome.locator(".welcome-target");
  await expect(target).toBeVisible();
  await expect(target).toContainText("Send to");
  await expect(target.locator("input[value=open]")).toBeChecked();
  const prompt = "New project: a temperature logger";
  await welcome.locator("textarea").fill(prompt);
  await expect(target.locator("input[value=new]")).toBeChecked(); // the prompt decides until the user picks
  await target.locator("input[value=open]").check();
  await welcome.locator("textarea").fill(prompt + " with an LED");
  await expect(target.locator("input[value=open]")).toBeChecked(); // an explicit choice stays
  await target.locator("input[value=new]").check();
  await expect(welcome.locator("textarea")).toHaveValue(prompt + " with an LED");
  await welcome.locator(".welcome-form button[type=submit]").click();
  await expect(welcome.locator(".welcome-card")).toBeVisible();
  await expect(page.locator("#chat .ch-msg.me", { hasText: "temperature logger" })).toHaveCount(0);
  await welcome.locator("[data-decline]").click();
  await expect(welcome.locator(".welcome-card")).toBeHidden();
  await expect(welcome.locator("textarea")).toHaveValue(prompt + " with an LED");
  await expect(target.locator("input[value=new]")).toBeChecked();
});

test("the App menu's New project entry opens the welcome with the new-project target", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  await page.evaluate(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/v6/?view=sch");
  await expect(page.locator("#welcome")).toBeHidden();
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByText("New project", { exact: true }).click();
  await expect(page.locator("#welcome")).toBeVisible();
  await expect(page.locator("#welcome .welcome-target input[value=new]")).toBeChecked();
});

test("the Home button stays in a narrow top bar and brings the home screen back; the menu starts with Home", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.goto("/?welcome=1");
  const welcome = page.locator("#welcome");
  await expect(welcome).toBeVisible();
  await welcome.locator(".welcome-continue").click();
  await expect(welcome).toBeHidden();
  const home = page.getByRole("button", { name: "Home", exact: true });
  await expect(home).toBeVisible(); // the house is there at every width; only the name is dropped
  await expect(home.locator("span")).toBeHidden();
  if (process.env.E2E_SHOT) await page.screenshot({ path: process.env.E2E_SHOT, clip: { x: 0, y: 0, width: 900, height: 120 } });
  await home.click();
  await expect(welcome).toBeVisible();
  await welcome.locator(".welcome-continue").click();
  await page.locator("#menu-btn").click();
  await expect(page.locator("#menu [role=menuitem], #menu button").first()).toContainText("Home");
  await page.locator("#menu").getByText("Home: projects and examples", { exact: true }).click();
  await expect(welcome).toBeVisible();
});
