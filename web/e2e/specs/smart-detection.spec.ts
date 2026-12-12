/**
 * Fork additions -- Insights page: occupancy, alerts, visitors, pets, models.
 */

import { test, expect } from "../fixtures/frigate-test";

const NOW = Date.now() / 1000;

const OCCUPANCY = {
  enabled: true,
  labels: ["person", "car"],
  bucket_minutes: 5,
  cameras: { front_door: { porch: { person: 2 }, drive: {} } },
};

const HISTORY = {
  camera: "front_door",
  zone: "porch",
  label: null,
  bucket_minutes: 5,
  points: Array.from({ length: 12 }, (_, i) => ({
    time: NOW - (12 - i) * 300,
    max: i % 3,
    avg: (i % 3) / 2,
  })),
};

const ALERTS = [
  {
    id: "1-abc",
    camera: "front_door",
    kind: "taken_away",
    label: "bicycle",
    object_id: "x",
    zones: ["drive"],
    box: [1, 2, 3, 4],
    time: NOW - 600,
    snapshot: "",
    acknowledged: false,
  },
];

const VISITORS = {
  after: NOW - 86400,
  before: NOW,
  cameras: ["front_door"],
  zones: [],
  visits: [
    {
      start: NOW - 300,
      end: NOW - 200,
      duration: 100,
      ongoing: false,
      cameras: ["front_door"],
      zones: ["porch"],
      names: [],
      known: false,
      event_ids: ["a"],
      cover_event_id: "a",
    },
    {
      start: NOW - 4000,
      end: NOW - 3900,
      duration: 100,
      ongoing: false,
      cameras: ["front_door"],
      zones: [],
      names: ["Sam"],
      known: true,
      event_ids: ["b"],
      cover_event_id: "b",
    },
  ],
};

const PETS = {
  configured: true,
  pets: [
    {
      name: "Milo",
      label: "cat",
      sub_label: null,
      visible_now: [],
      last_seen: {
        camera: "backyard",
        zones: [],
        time: NOW - 1200,
        event_id: "c",
      },
      today_by_camera: { backyard: 3 },
      recent: [],
    },
  ],
};

const MODELS = {
  shared_devices: ["edgetpu:usb"],
  models: [
    {
      scene: "default",
      path: "/edgetpu_model.tflite",
      width: 320,
      height: 320,
      model_type: "ssd",
      labels: ["person", "car"],
      devices: [{ device: "edgetpu:usb", shared: true }],
      cameras: ["front_door", "backyard"],
    },
    {
      scene: "porch",
      path: "/config/model_cache/porch.tflite",
      width: 320,
      height: 320,
      model_type: "ssd",
      labels: ["person", "package"],
      devices: [{ device: "edgetpu:usb", shared: true }],
      cameras: ["garage"],
    },
  ],
};

test.describe("Insights page @high @mobile", () => {
  test.beforeEach(async ({ frigateApp }) => {
    const page = frigateApp.page;
    await page.route("**/api/smart/occupancy", (route) =>
      route.fulfill({ json: OCCUPANCY }),
    );
    await page.route("**/api/smart/occupancy/history**", (route) =>
      route.fulfill({ json: HISTORY }),
    );
    await page.route("**/api/smart/alerts**", (route) =>
      route.fulfill({ json: ALERTS }),
    );
    await page.route("**/api/smart/visitors**", (route) =>
      route.fulfill({ json: VISITORS }),
    );
    await page.route("**/api/smart/pets", (route) =>
      route.fulfill({ json: PETS }),
    );
    await page.route("**/api/smart/models", (route) =>
      route.fulfill({ json: MODELS }),
    );
  });

  test("shows live zone counts and a history graph", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/insights", "text=Zone occupancy");
    const page = frigateApp.page;

    await expect(page.getByText("person: 2")).toBeVisible();
    await expect(page.getByText(/porch on/i)).toBeVisible();
    await expect(page.locator(".apexcharts-canvas")).toBeVisible();
  });

  test("lists taken away alerts", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/insights?tab=alerts", "text=Taken away");
    const page = frigateApp.page;

    await expect(page.getByText("bicycle")).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Mark as seen" }),
    ).toBeVisible();
  });

  test("visitor log hides known people on request", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait(
      "/insights?tab=visitors",
      "text=Unknown person",
    );
    const page = frigateApp.page;

    await expect(page.getByText("Sam")).toBeVisible();
    await page.getByLabel("Unknown people only").click();
    await expect(page.getByText("Sam")).toHaveCount(0);
    await expect(page.getByText("Unknown person")).toBeVisible();
  });

  test("pet finder shows where a pet was last seen", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/insights?tab=pets", "text=Milo");

    await expect(
      frigateApp.page.getByText(/Last seen on .*20 minutes ago/),
    ).toBeVisible();
  });

  test("models tab shows a shared Coral", async ({ frigateApp }) => {
    await frigateApp.gotoAndWait("/insights?tab=models", "text=Runs:");
    const page = frigateApp.page;

    await expect(page.getByText("Runs: default, porch")).toBeVisible();
    await expect(page.getByText("Shared", { exact: true })).toBeVisible();
  });
});
