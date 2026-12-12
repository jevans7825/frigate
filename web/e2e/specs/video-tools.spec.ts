/**
 * Fork additions -- Phase 2 video tools: instant rewind, the History tools
 * menu (enhance, share links, evidence packs), the multi-angle player,
 * audio review, and highlight reels.
 */

import { test, expect, type FrigateApp } from "../fixtures/frigate-test";

const now = Math.floor(Date.now() / 1000);
const playbackTime = now - 300;

const RECORDING_CAMERAS = {
  cameras: {
    front_door: {
      record: { enabled: true, enabled_in_config: true },
      audio: { enabled: true, enabled_in_config: true },
    },
    backyard: { record: { enabled: true, enabled_in_config: true } },
    garage: { record: { enabled: true, enabled_in_config: true } },
  },
};

async function withRecordingCameras(frigateApp: FrigateApp) {
  await frigateApp.installDefaults({ config: RECORDING_CAMERAS });
}

async function openRecordingView(frigateApp: FrigateApp) {
  const page = frigateApp.page;
  await page.route("**/api/*/recordings**", (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route("**/api/recordings/unavailable**", (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route("**/api/*/recordings/coverage**", (route) =>
    route.fulfill({
      json: {
        spans: [
          {
            start_time: playbackTime - 3600,
            end_time: playbackTime + 600,
            streams: ["main"],
          },
        ],
        codecs_compatible: true,
        streams: {
          main: {
            video_codec: "h264",
            audio_rate: null,
            audio_codec: null,
            has_audio: false,
            bitrate: 2_000_000,
          },
        },
      },
    }),
  );

  await frigateApp.goto(`/review?timestamp=front_door_${playbackTime}`);
}

async function openTool(frigateApp: FrigateApp, name: RegExp) {
  await frigateApp.page
    .getByTestId("playback-tools")
    .click({ timeout: 15_000 });
  await frigateApp.page.getByRole("menuitem", { name }).click();
  const dialog = frigateApp.page.getByRole("dialog");
  await expect(dialog).toBeVisible({ timeout: 5_000 });
  return dialog;
}

test.describe("Instant rewind @high @mobile", () => {
  test("jumps from live into the recording", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    await frigateApp.goto("/#front_door");
    const page = frigateApp.page;

    await page.getByTestId("instant-rewind").click();
    await page.getByRole("menuitem", { name: "30 seconds ago" }).click();
    await expect(page).toHaveURL(/\/review/);
  });

  test("is hidden for cameras that don't record", async ({ frigateApp }) => {
    await frigateApp.goto("/#front_door");
    await expect(
      frigateApp.page.getByRole("button", { name: /back/i }).first(),
    ).toBeVisible();
    await expect(frigateApp.page.getByTestId("instant-rewind")).toHaveCount(0);
  });
});

test.describe("History tools @high @mobile", () => {
  test("creates a share link", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    const posted: unknown[] = [];
    await page.route("**/api/share_links", (route) =>
      route.fulfill({ json: [] }),
    );
    await page.route("**/api/front_door/share", (route) => {
      posted.push(route.request().postDataJSON());
      return route.fulfill({
        json: {
          id: "tok_abcdefghijklmnopqrstuvwxyz",
          camera: "front_door",
          start_time: playbackTime - 15,
          end_time: playbackTime + 15,
          title: "",
          created_by: "admin",
          created_at: now,
          expires_at: now + 86400,
          views: 0,
          path: "api/share/tok_abcdefghijklmnopqrstuvwxyz",
        },
      });
    });

    await openRecordingView(frigateApp);
    const dialog = await openTool(frigateApp, /share a clip link/i);
    await dialog.getByTestId("share-create").click();

    await expect(dialog.getByTestId("share-url")).toHaveValue(
      /\/api\/share\/tok_abcdefghijklmnopqrstuvwxyz$/,
    );
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ expires_hours: 24 });
  });

  test("evidence pack links to the zip", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    await openRecordingView(frigateApp);
    const dialog = await openTool(frigateApp, /evidence pack/i);

    await dialog
      .getByLabel("Include the same time from every other camera")
      .click();
    await expect(dialog.getByTestId("evidence-download")).toHaveAttribute(
      "href",
      /api\/(front_door\/start\/\d+\/end\/\d+|review\/[^/]+)\/evidence\.zip\?include_other_cameras=true/,
    );
  });

  test("evidence pack uses the chosen seconds before and after", async ({
    frigateApp,
  }) => {
    await withRecordingCameras(frigateApp);
    await openRecordingView(frigateApp);
    const dialog = await openTool(frigateApp, /evidence pack/i);

    await dialog.locator("#evidence-before").fill("45");
    await dialog.locator("#evidence-after").fill("15");

    const link = dialog.getByTestId("evidence-download");
    await expect
      .poll(async () => {
        const href = (await link.getAttribute("href")) ?? "";

        if (href.includes("/review/")) {
          return href.includes("before=45&after=15");
        }

        const match = href.match(/start\/(\d+)\/end\/(\d+)/);
        return (
          !!match && Math.abs(Number(match[2]) - Number(match[1]) - 60) <= 1
        );
      })
      .toBe(true);
  });

  test("enhance requests an enhanced frame", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    await openRecordingView(frigateApp);
    // after the broad recordings route, which would otherwise answer this
    const requested: string[] = [];
    await page.route(
      "**/api/front_door/recordings/*/enhanced.jpg**",
      (route) => {
        requested.push(route.request().url());
        return route.fulfill({ status: 404, body: "" });
      },
    );

    const dialog = await openTool(frigateApp, /enhance this frame/i);
    await dialog.getByRole("radio", { name: "3x" }).click();
    await dialog.getByTestId("enhance-run").click();

    await expect.poll(() => requested.length).toBe(1);
    expect(requested[0]).toContain("scale=3");
  });

  test("enhance shows combined frames and marks AI results", async ({
    frigateApp,
  }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    await openRecordingView(frigateApp);
    const requested: string[] = [];
    // a 1x1 JPEG is enough for the browser to show a picture
    const pixel = Buffer.from(
      "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==",
      "base64",
    );
    await page.route(
      "**/api/front_door/recordings/*/enhanced.jpg**",
      (route) => {
        requested.push(route.request().url());
        return route.fulfill({
          status: 200,
          contentType: "image/jpeg",
          headers: {
            "x-frames-used": "7",
            "x-frames-total": "9",
            "x-enhance-ai": "true",
          },
          body: pixel,
        });
      },
    );

    const dialog = await openTool(frigateApp, /enhance this frame/i);
    await dialog.getByRole("switch", { name: /ai upscale/i }).click();
    await dialog.getByRole("switch", { name: /straighten/i }).click();
    await dialog.getByTestId("enhance-run").click();

    await expect(dialog.getByTestId("enhance-frames")).toHaveText(
      /7 of 9 frames/,
    );
    await expect(dialog.getByTestId("enhance-ai-notice")).toBeVisible();
    expect(requested[0]).toContain("ai=true");
    expect(requested[0]).toContain("straighten=true");
  });

  test("read plate lists the likely readings", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    await openRecordingView(frigateApp);
    await page.route("**/api/front_door/recordings/*/read_text**", (route) =>
      route.fulfill({
        json: {
          success: true,
          candidates: [
            { text: "ABC123", confidence: 0.82, votes: 6 },
            { text: "A8C123", confidence: 0.12, votes: 1 },
          ],
          frames_read: 10,
          frames_with_text: 8,
        },
      }),
    );

    const dialog = await openTool(frigateApp, /enhance this frame/i);
    await dialog.getByTestId("enhance-read").click();

    const reading = dialog.getByTestId("enhance-reading");
    await expect(reading).toContainText("ABC123");
    await expect(reading).toContainText("82% sure");
    await expect(reading).toContainText("A8C123");
  });

  test("read plate explains when LPR is off", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    await openRecordingView(frigateApp);
    await page.route("**/api/front_door/recordings/*/read_text**", (route) =>
      route.fulfill({
        status: 409,
        json: { success: false, reason: "lpr_disabled", message: "off" },
      }),
    );

    const dialog = await openTool(frigateApp, /enhance this frame/i);
    await dialog.getByTestId("enhance-read").click();

    await expect(dialog.getByTestId("enhance-reading")).toContainText(
      /license plate recognition/i,
    );
  });
});

test.describe("Multi-angle player @medium @mobile", () => {
  test("shows a tile for each chosen camera", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    await page.route("**/api/*/recordings**", (route) =>
      route.fulfill({ json: [] }),
    );

    await frigateApp.goto(
      `/multiview?cameras=front_door,backyard&t=${playbackTime}`,
    );

    await expect(page.getByTestId("multiview-front_door")).toBeVisible();
    await expect(page.getByTestId("multiview-backyard")).toBeVisible();
    await expect(page.getByTestId("multiview-garage")).toHaveCount(0);

    await page.getByRole("button", { name: "garage" }).click();
    await expect(page.getByTestId("multiview-garage")).toBeVisible();
  });

  test("moves cameras and follows a person", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    let followRequests = 0;
    await page.route("**/api/*/recordings**", (route) =>
      route.fulfill({ json: [] }),
    );
    await page.route("**/api/smart/follow/backyard/recorded**", (route) => {
      followRequests += 1;
      return route.fulfill({ json: { max_zoom: 3, tracks: [] } });
    });

    await frigateApp.goto(
      `/multiview?cameras=front_door,backyard&t=${playbackTime}`,
    );

    const tiles = page.locator(
      "[data-testid^='multiview-']:not([data-testid*='handle'])",
    );
    await expect(tiles.first()).toHaveAttribute(
      "data-testid",
      "multiview-front_door",
    );

    await page.getByRole("button", { name: "Move backyard earlier" }).click();
    await expect(tiles.first()).toHaveAttribute(
      "data-testid",
      "multiview-backyard",
    );
    await expect(page).toHaveURL(
      /cameras=backyard%2Cfront_door|cameras=backyard,front_door/,
    );

    await page
      .getByRole("button", {
        name: "Follow a person on backyard (virtual PTZ)",
      })
      .click();
    await expect.poll(() => followRequests).toBeGreaterThan(0);
  });
});

test.describe("Audio review @medium @mobile", () => {
  test("lists heard sounds and loudness", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    const dayStart = new Date();
    dayStart.setHours(0, 0, 0, 0);
    const after = dayStart.getTime() / 1000;

    await page.route("**/api/front_door/audio/review**", (route) =>
      route.fulfill({
        json: {
          camera: "front_door",
          after,
          before: now,
          bucket: 300,
          timeline: [
            { time: after, dBFS: -40 },
            { time: after + 300, dBFS: -12 },
          ],
          loud: [{ start_time: after + 300, end_time: after + 310, peak: -12 }],
          sounds: [
            {
              id: "rev-bark",
              camera: "front_door",
              start_time: after + 305,
              end_time: after + 309,
              severity: "detection",
              labels: ["bark"],
              objects: [],
            },
          ],
        },
      }),
    );

    await frigateApp.goto("/audio");

    await expect(page.getByTestId("loudness-chart")).toBeVisible();
    await expect(page.getByText("Sounds Frigate heard")).toBeVisible();
    await expect(page.getByText("-12 dBFS").first()).toBeVisible();
  });
});

test.describe("Highlight reels @medium @mobile", () => {
  test("starts building a reel", async ({ frigateApp }) => {
    await withRecordingCameras(frigateApp);
    const page = frigateApp.page;
    const posted: unknown[] = [];
    await page.route("**/api/front_door/highlights", (route) => {
      posted.push(route.request().postDataJSON());
      return route.fulfill({ status: 202, json: { success: true } });
    });

    await frigateApp.goto("/highlights");
    await page.getByTestId("build-reel").click();

    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toMatchObject({ severity: ["alert"] });
  });
});
