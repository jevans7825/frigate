/**
 * Fork additions -- wall display and tracked object notes and tags.
 */

import { test, expect } from "../fixtures/frigate-test";

const HOUSEHOLD_STATUS = {
  camera_offline: { enabled: true, offline: {} },
  tamper: { enabled: false, cameras: {} },
  mail: {
    enabled: true,
    camera: "front_door",
    zone: "letterbox",
    state: "delivered",
    last_delivery: 1765500000,
    event_id: "abc",
    collected_at: null,
  },
  bin_night: {
    enabled: true,
    camera: "front_door",
    state: "due",
    tonight: ["Rubbish", "Recycling"],
    next_collection: "2026-12-15",
    next_bins: ["Rubbish", "Recycling"],
  },
};

test.describe("Wall display @high @mobile", () => {
  test("shows every camera without the app menus", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/wall", "[data-camera]");
    const page = frigateApp.page;

    for (const camera of ["front_door", "backyard", "garage"]) {
      await expect(page.locator(`[data-camera='${camera}']`)).toBeVisible();
    }

    await expect(page.locator("#pageRoot")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Exit" })).toBeVisible();
  });

  test("household banners mark mail collected and bins out", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    const posted: string[] = [];
    await page.route("**/api/household/status", (route) =>
      route.fulfill({ json: HOUSEHOLD_STATUS }),
    );
    await page.route("**/api/household/mail/collected", (route) => {
      posted.push("mail");
      return route.fulfill({ json: { success: true } });
    });
    await page.route("**/api/household/bins/out", (route) => {
      posted.push("bins");
      return route.fulfill({ json: { success: true } });
    });

    await frigateApp.gotoAndWait("/wall", "[data-camera]");

    await expect(page.getByText(/Mail's here/)).toBeVisible();
    await expect(
      page.getByText("Bin night: Rubbish, Recycling out tonight"),
    ).toBeVisible();

    await page.getByRole("button", { name: "Collected" }).click();
    await page.getByRole("button", { name: "They're out" }).click();
    await expect.poll(() => posted).toEqual(["mail", "bins"]);
  });

  test("cycle mode shows one camera at a time", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/wall?cycle=30", "[data-camera]");
    await expect(frigateApp.page.locator("[data-camera]:visible")).toHaveCount(
      1,
    );
  });
});

test.describe("Tracked object notes and tags @high", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "The detail dialog layout differs on mobile",
  );

  test("adds a tag and saves notes", async ({ frigateApp }) => {
    const page = frigateApp.page;
    const saved: unknown[] = [];
    let note = {
      event_id: "",
      notes: "",
      tags: [] as string[],
      updated_by: null,
      updated_at: null,
    };

    await page.route("**/api/events/notes/tags", (route) =>
      route.fulfill({ json: [{ tag: "parcel", count: 3 }] }),
    );
    await page.route("**/api/events/*/notes", async (route) => {
      if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON();
        saved.push(body);
        note = { ...note, ...body };
      }

      await route.fulfill({ json: note });
    });

    await frigateApp.goto("/explore?labels=person");
    const firstResult = page.locator("[data-start]").first();
    await expect(firstResult).toBeVisible({ timeout: 10_000 });
    await firstResult.click();

    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "+ parcel" }).click();
    await expect.poll(() => saved).toEqual([{ tags: ["parcel"] }]);
    await expect(dialog.getByText("parcel", { exact: true })).toBeVisible();

    await dialog
      .getByPlaceholder(
        "Add your own notes, such as who this was or what happened",
      )
      .fill("Courier left it by the door");
    await dialog.getByRole("button", { name: "Save", exact: true }).click();
    await expect
      .poll(() => saved)
      .toEqual([
        { tags: ["parcel"] },
        { notes: "Courier left it by the door" },
      ]);
  });
});
