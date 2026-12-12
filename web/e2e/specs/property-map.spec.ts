/**
 * Fork additions -- Phase 4 property map: live map, coverage map, journeys
 * across cameras, the sound locator, the map editor, and Follow handing off
 * to the next camera.
 */

import { test, expect, type FrigateApp } from "../fixtures/frigate-test";

const NOW = Date.now() / 1000;

const LAYOUT = {
  width: 1000,
  height: 600,
  meters_per_unit: 0.05,
  cameras: {
    front_door: {
      x: 200,
      y: 500,
      direction: 0,
      fov: 90,
      range: 300,
      calibration: [],
      audio_offset: 0,
    },
    backyard: {
      x: 800,
      y: 100,
      direction: 200,
      fov: 100,
      range: 350,
      calibration: [],
      audio_offset: 0,
    },
  },
  walls: [
    [
      [400, 200],
      [600, 200],
    ],
  ],
  boundary: [
    [20, 20],
    [980, 20],
    [980, 580],
    [20, 580],
  ],
  links: [["front_door", "backyard"]],
};

const MAP = {
  layout: LAYOUT,
  has_image: false,
  cameras: {
    front_door: { audio: true, width: 1280, height: 720 },
    backyard: { audio: true, width: 1280, height: 720 },
    garage: { audio: false, width: 1280, height: 720 },
  },
  cross_camera: {
    enabled: true,
    labels: ["person"],
    max_gap: 30,
    max_speed: 4,
    min_score: 0.5,
  },
  sound_locator: { enabled: true, window: 2, merge_gap: 10 },
};

const LIVE = {
  time: NOW,
  objects: [
    {
      camera: "front_door",
      id: "obj-1",
      label: "person",
      sub_label: "Sam",
      stationary: false,
      identity: "p1",
      x: 220,
      y: 380,
    },
    {
      camera: "backyard",
      id: "obj-2",
      label: "dog",
      sub_label: null,
      stationary: true,
      identity: null,
      x: 700,
      y: 250,
    },
  ],
  levels: { front_door: -30 },
  sounds: [],
};

const JOURNEYS = {
  journeys: [
    {
      identity: "p1",
      label: "person",
      names: ["Sam"],
      start_time: NOW - 600,
      end_time: NOW - 560,
      cameras: ["front_door", "backyard"],
      score: 0.82,
      segments: [
        {
          camera: "front_door",
          event_id: "ev-a",
          label: "person",
          sub_label: "Sam",
          start_time: NOW - 600,
          end_time: NOW - 590,
          has_snapshot: true,
          link_id: null,
          gap: null,
          score: null,
          reasons: [],
          path: [
            [200, 450, NOW - 599],
            [300, 300, NOW - 592],
          ],
        },
        {
          camera: "backyard",
          event_id: "ev-b",
          label: "person",
          sub_label: null,
          start_time: NOW - 585,
          end_time: NOW - 560,
          has_snapshot: true,
          link_id: "l1",
          gap: 5,
          score: 0.82,
          reasons: ["quick", "only_candidate"],
          path: [
            [650, 250, NOW - 584],
            [760, 160, NOW - 570],
          ],
        },
      ],
    },
  ],
};

const SOUNDS = {
  sounds: [
    {
      id: "s1",
      label: "bark",
      start_time: NOW - 300,
      end_time: NOW - 290,
      levels: { backyard: -18, front_door: -41 },
      loudest_camera: "backyard",
      x: 720,
      y: 220,
      radius: 60,
      ongoing: false,
    },
  ],
};

async function mockMap(frigateApp: FrigateApp, map = MAP) {
  const page = frigateApp.page;
  await page.route("**/api/property-map", (route) =>
    route.request().method() === "GET"
      ? route.fulfill({ json: map })
      : route.fallback(),
  );
  await page.route("**/api/property-map/live", (route) =>
    route.fulfill({ json: LIVE }),
  );
  await page.route("**/api/property-map/journeys**", (route) =>
    route.fulfill({ json: JOURNEYS }),
  );
  await page.route("**/api/property-map/sounds**", (route) =>
    route.fulfill({ json: SOUNDS }),
  );
}

test.describe("Property map @high @mobile", () => {
  test.beforeEach(async ({ frigateApp }) => {
    await mockMap(frigateApp);
  });

  test("live map lists what the cameras see and follows it", async ({
    frigateApp,
  }) => {
    await frigateApp.gotoAndWait("/map", "text=On the map now");
    const page = frigateApp.page;

    await expect(page.getByTestId("map-camera-front_door")).toBeVisible();
    await expect(page.getByTestId("map-object-obj-1")).toBeVisible();
    await expect(page.getByTestId("map-row-obj-1")).toContainText("Sam");

    await page.getByRole("button", { name: "Follow" }).first().click();
    await expect(page).toHaveURL(/#backyard|#front_door/);
  });

  test("tapping a camera shows its live preview", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/map", "text=On the map now");
    const page = frigateApp.page;
    const requested: string[] = [];
    await page.route("**/api/front_door/latest.webp**", (route) => {
      requested.push(route.request().url());
      return route.fulfill({ status: 404, body: "" });
    });

    await page.getByTestId("map-camera-front_door").click();
    const preview = page.getByTestId("map-preview-front_door");
    await expect(preview).toBeVisible();
    // the picture refreshes while the preview is open
    await expect.poll(() => requested.length).toBeGreaterThan(1);

    await preview.getByRole("button", { name: "Open live view" }).click();
    await expect(page).toHaveURL(/#front_door/);
  });

  test("tapping the camera again closes the preview", async ({
    frigateApp,
  }) => {
    await frigateApp.gotoAndWait("/map", "text=On the map now");
    const page = frigateApp.page;

    await page.getByTestId("map-camera-front_door").click();
    await expect(page.getByTestId("map-preview-front_door")).toBeVisible();
    await page.getByRole("button", { name: "Close preview" }).click();
    await expect(page.getByTestId("map-preview-front_door")).toHaveCount(0);
  });

  test("coverage map shows blind spots", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/map?tab=coverage", "text=Blind spots");
    const page = frigateApp.page;
    const blind = page.getByTestId("coverage-blind");
    const before = await blind.textContent();

    // switching a camera off leaves more of the property unseen
    await page.getByRole("button", { name: "Backyard" }).click();
    await expect(blind).not.toHaveText(before ?? "");
    await expect(page.getByText("Blind spot area")).toBeVisible();
  });

  test("journeys show the cameras crossed and play them", async ({
    frigateApp,
  }) => {
    await frigateApp.gotoAndWait("/map?tab=journeys", "text=Confidence 82%");
    const page = frigateApp.page;

    await expect(page.getByTestId("journey-p1")).toContainText("Front Door");
    await expect(page.getByTestId("journey-p1")).toContainText("Backyard");
    await expect(page.getByText("quick hand over, only match")).toBeVisible();

    await page
      .getByTestId("journey-p1")
      .getByRole("button", { name: "Play across cameras" })
      .click();
    await expect(page).toHaveURL(/\/multiview\?journey=ev-a/);
  });

  test("sounds are placed on the map", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/map?tab=sounds", "text=Loudest at Backyard");
    const page = frigateApp.page;

    await expect(page.getByTestId("map-sound-s1")).toBeVisible();
    await page.getByTestId("sound-row-s1").click();
    await expect(page.getByText("-18 dB")).toBeVisible();
    await expect(
      page.getByTestId("sound-row-s1").getByRole("button", { name: "Listen" }),
    ).toBeVisible();
  });

  test("editor places a camera and saves", async ({ frigateApp }) => {
    const page = frigateApp.page;
    let saved: Record<string, unknown> | undefined;
    await page.route("**/api/property-map", (route) => {
      if (route.request().method() === "PUT") {
        saved = route.request().postDataJSON();
        return route.fulfill({ json: { success: true, layout: saved } });
      }

      return route.fallback();
    });

    await frigateApp.gotoAndWait("/map?tab=edit", "text=Map image");
    await page
      .getByTestId("map-camera-settings")
      .waitFor({ state: "detached" });
    await page.getByRole("button", { name: "Place" }).click();
    await page
      .getByTestId("property-map")
      .click({ position: { x: 60, y: 60 } });
    await expect(page.getByTestId("map-camera-garage")).toBeVisible();
    await expect(page.getByTestId("map-camera-settings")).toBeVisible();

    await page.getByRole("button", { name: "Save map" }).click();
    await expect.poll(() => saved !== undefined).toBe(true);
    expect(Object.keys((saved?.cameras as object) ?? {})).toContain("garage");
  });
});

test.describe("Property map empty @medium", () => {
  test("asks an admin to set up the map", async ({ frigateApp }) => {
    await mockMap(frigateApp, {
      ...MAP,
      layout: { ...LAYOUT, cameras: {}, links: [] },
    });
    await frigateApp.gotoAndWait("/map", "text=Set up the map");
    await frigateApp.page
      .getByRole("button", { name: "Set up the map" })
      .click();
    await expect(frigateApp.page).toHaveURL(/tab=edit/);
  });
});

test.describe("Follow across cameras @high", () => {
  test("live Follow hands off to the next camera", async ({ frigateApp }) => {
    await frigateApp.installDefaults({
      config: {
        property_map: {
          cross_camera: {
            enabled: true,
            labels: ["person"],
            max_gap: 30,
            max_speed: 4,
            min_score: 0.5,
            retain_days: 30,
          },
          sound_locator: {
            enabled: true,
            window: 2,
            merge_gap: 10,
            retain_days: 30,
          },
        },
      },
    });
    const page = frigateApp.page;
    let gone = false;
    let polls = 0;
    await page.route("**/api/smart/follow/front_door", (route) => {
      polls += 1;
      return route.fulfill({
        json: {
          width: 1280,
          height: 720,
          max_zoom: 3,
          // seen at first, then gone from this camera
          objects: !gone
            ? [
                {
                  id: "obj-1",
                  label: "person",
                  box: [100, 100, 300, 600],
                  stationary: false,
                  score: 0.9,
                },
              ]
            : [],
        },
      });
    });
    await page.route("**/api/smart/follow/backyard", (route) =>
      route.fulfill({
        json: { width: 1280, height: 720, max_zoom: 3, objects: [] },
      }),
    );
    await page.route("**/api/property-map/handoff/obj-1", (route) =>
      route.fulfill({
        json: {
          found: true,
          camera: "backyard",
          object_id: "obj-9",
          label: "person",
          identity: "p1",
        },
      }),
    );

    await frigateApp.goto("/#front_door");
    await page.getByLabel("Follow (virtual PTZ)").click();
    // let Follow pick the person up before they walk out of view
    await expect.poll(() => polls).toBeGreaterThan(2);
    gone = true;
    await expect(page).toHaveURL(/#backyard/, { timeout: 15_000 });
    await expect(page.getByText("Following on Backyard").first()).toBeVisible();
  });
});
