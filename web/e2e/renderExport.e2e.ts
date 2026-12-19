import { expect, open, test } from "./helpers";

test("the command menu's Export group offers the four PDF and SVG exports and the board DXF", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#menu-btn").click();
  const menu = page.locator("#menu");
  for (const label of ["Export schematic as PDF", "Export schematic as SVG", "Export board as PDF", "Export board as SVG", "Export board as DXF"]) {
    await expect(menu.getByRole("menuitem", { name: label })).toBeVisible();
  }
  await expect(menu.getByRole("menuitem", { name: "Export schematic as DXF" })).toHaveCount(0);
});

test("the DXF entry opens the options dialog with Edge.Cuts ticked and Export needs a layer", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Export board as DXF" }).click();
  const dlg = page.getByRole("dialog", { name: "Export board as DXF" });
  await expect(dlg.locator("input[value='Edge.Cuts']")).toBeChecked();
  await expect(dlg.locator("input[value='F.Cu']")).not.toBeChecked();
  await expect(dlg.locator("input[name=drill]")).not.toBeChecked();
  await dlg.locator("input[value='Edge.Cuts']").uncheck();
  await expect(dlg.getByText("Choose at least one layer to export.")).toBeVisible();
  await dlg.getByRole("button", { name: "Export", exact: true }).click();
  await expect(dlg).toBeVisible();
  await dlg.getByRole("button", { name: "Cancel" }).click();
  await expect(dlg).toHaveCount(0);
});
