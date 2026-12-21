/**
 * Fork addition -- the Plates page: every plate read, a summary per plate,
 * search, and links into Explore.
 */

import { test, expect } from "../fixtures/frigate-test";

const NOW = Date.now() / 1000;

const SIGHTINGS = [
  {
    id: "3.0-c",
    camera: "front_door",
    label: "car",
    plate: "CL58GX",
    score: 1,
    name: "Jayden",
    start_time: NOW - 300,
    has_snapshot: true,
    has_clip: true,
    closeup: "9.0-z",
  },
  {
    id: "2.0-b",
    camera: "backyard",
    label: "car",
    plate: "XYZ123",
    score: 0.86,
    name: null,
    start_time: NOW - 3600,
    has_snapshot: true,
    has_clip: true,
    closeup: null,
  },
  {
    id: "1.0-a",
    camera: "front_door",
    label: "car",
    plate: "CL58GX",
    score: 0.92,
    name: "Jayden",
    start_time: NOW - 7200,
    has_snapshot: false,
    has_clip: true,
    closeup: null,
  },
];

const PLATES = [
  {
    plate: "CL58GX",
    count: 2,
    first_seen: NOW - 7200,
    last_seen: NOW - 300,
    last_event: "3.0-c",
    name: "Jayden",
    cameras: ["front_door"],
  },
  {
    plate: "XYZ123",
    count: 1,
    first_seen: NOW - 3600,
    last_seen: NOW - 3600,
    last_event: "2.0-b",
    name: null,
    cameras: ["backyard"],
  },
];

test.describe("Plates page @medium @mobile", () => {
  test("lists plates and sightings, and searches by plate", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    const queries: (string | null)[] = [];

    await page.route("**/api/plate-zoom/plates**", (route) => {
      const query = new URL(route.request().url()).searchParams.get("query");
      queries.push(query);
      const sightings = query
        ? SIGHTINGS.filter((s) => s.plate === query)
        : SIGHTINGS;
      return route.fulfill({
        json: {
          plates: query ? PLATES.filter((p) => p.plate === query) : PLATES,
          sightings,
          total: sightings.length,
        },
      });
    });

    await frigateApp.gotoAndWait("/plates", "text=Seen 2 times");
    await expect(page.getByText("3 sightings")).toBeVisible();
    await expect(page.getByText("Plate zoom close-up")).toBeVisible();
    await page.screenshot({ path: "test-results/plates.png", fullPage: true });

    await page.getByRole("button", { name: /XYZ123/ }).click();
    await expect(page.getByText("1 sighting", { exact: true })).toBeVisible();
    expect(queries).toContain("XYZ123");
    await expect(
      page.getByRole("link", { name: "Open in Explore" }),
    ).toHaveAttribute("href", "/explore?recognized_license_plate=XYZ123");

    // a sighting opens that car in Explore
    await expect(
      page.locator('a[href="/explore?event_id=2.0-b"]'),
    ).toBeVisible();
  });
});
