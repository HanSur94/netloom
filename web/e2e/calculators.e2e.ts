// Calculators dialog: command menu > Tools > Calculators, against the real server.

import { expect, open, test } from "./helpers";

async function openCalculators(page: import("@playwright/test").Page) {
  await open(page, "sch");
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Calculators" }).click();
  const dlg = page.locator("#calculators .dlg.calc");
  await expect(dlg).toBeVisible();
  return dlg;
}

test("trace width reference case shows 0.93 mm and the IPC-2221 value, Escape closes", async ({ page }) => {
  const dlg = await openCalculators(page);
  await expect(dlg.locator('[data-mode="trace-width"]')).toHaveAttribute("aria-pressed", "true");
  await dlg.locator("[data-run]").click();
  const res = dlg.locator(".calc-res");
  await expect(res).toContainText("0.93 mm");
  await expect(res).toContainText("IPC-2221: 0.78 mm");
  await page.keyboard.press("Escape");
  await expect(page.locator("#calculators")).toBeHidden();
});

test("the route's 400 error text replaces the result", async ({ page }) => {
  const dlg = await openCalculators(page);
  await dlg.getByLabel("Current in A").fill("0");
  await dlg.getByLabel("Current in A").press("Enter");
  const res = dlg.locator(".calc-res");
  await expect(res).toContainText("current_a must be > 0");
  await expect(res).not.toContainText("Server not reachable");
  await expect(res).not.toContainText("mm");
});

test("impedance and via current modes answer, and editor keys stay out of the dialog", async ({ page }) => {
  const dlg = await openCalculators(page);
  await dlg.locator('[data-mode="impedance"]').click();
  await dlg.locator("[data-run]").click();
  await expect(dlg.locator(".calc-res")).toContainText("Ω");
  await dlg.locator('[data-shape="stripline"]').click();
  await dlg.locator("[data-run]").click();
  await expect(dlg.locator(".calc-res")).toContainText("46.80 Ω");
  await dlg.locator('[data-mode="via-current"]').click();
  await dlg.locator("[data-run]").click();
  await expect(dlg.locator(".calc-res")).toContainText("1.68 A");
  await page.keyboard.press("2"); // would switch to the PCB view if it reached the shell
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
});
