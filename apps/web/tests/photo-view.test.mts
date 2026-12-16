import assert from "node:assert/strict";
import { test } from "node:test";
import { fit, isStart, keyAction, START, viewReducer, ZOOMS, type ViewAction, type ViewState } from "../src/lib/photo/view.ts";

const run = (actions: ViewAction[], from: ViewState = START) => actions.reduce(viewReducer, from);
const key = (k: string, mods: Partial<{ shiftKey: boolean; ctrlKey: boolean; metaKey: boolean; altKey: boolean }> = {}) =>
  ({ key: k, shiftKey: false, ctrlKey: false, metaKey: false, altKey: false, ...mods });

test("each photo opens at its original angle and 100%", () => {
  assert.deepEqual(START, { zoom: 0, angle: 0 });
  assert.equal(isStart(START), true);
});

test("rotate right and left turn by 90 degrees and wrap round", () => {
  assert.equal(run(["rotate_right"]).angle, 90);
  assert.equal(run(["rotate_right", "rotate_right"]).angle, 180);
  assert.equal(run(["rotate_right", "rotate_right", "rotate_right"]).angle, 270);
  assert.equal(run(["rotate_right", "rotate_right", "rotate_right", "rotate_right"]).angle, 0);
  assert.equal(run(["rotate_left"]).angle, 270);
  assert.equal(run(["rotate_left", "rotate_left"]).angle, 180);
  assert.equal(run(["rotate_right", "rotate_left"]).angle, 0);
});

test("turning keeps the zoom; zooming keeps the angle", () => {
  const s = run(["zoom_in", "zoom_in", "rotate_right"]);
  assert.deepEqual(s, { zoom: 2, angle: 90 });
  assert.deepEqual(run(["zoom_out"], s), { zoom: 1, angle: 90 });
});

test("zoom stays within its steps; a click on the picture cycles back to 100%", () => {
  assert.equal(run(["zoom_out"]).zoom, 0);
  const max = run(Array(10).fill("zoom_in"));
  assert.equal(max.zoom, ZOOMS.length - 1);
  assert.equal(viewReducer(max, "zoom_cycle").zoom, 0);
  assert.equal(viewReducer(START, "zoom_cycle").zoom, 1);
});

test("Reset puts both angle and zoom back", () => {
  const s = run(["zoom_in", "rotate_left"]);
  assert.equal(isStart(s), false);
  assert.deepEqual(viewReducer(s, "reset"), START);
  assert.equal(isStart(run(["rotate_right"])), false);
  assert.equal(isStart(run(["zoom_in"])), false);
});

test("upright at 100%: the picture fills the viewer's width exactly (as before rotation)", () => {
  // A portrait camera photo, 3000 x 4000, in a viewer 600 px wide.
  assert.deepEqual(fit(3000, 4000, 600, 0, 0), { frameW: 600, frameH: 800, imgW: 600, imgH: 800 });
  assert.deepEqual(fit(3000, 4000, 600, 180, 0), { frameW: 600, frameH: 800, imgW: 600, imgH: 800 });
});

test("on its side at 100%: width and height swap and the turned picture fits the width, uncropped", () => {
  for (const angle of [90, 270] as const) {
    const f = fit(3000, 4000, 600, angle, 0)!;
    // The image element is 450 x 600 before turning; turned, it takes 600 x 450.
    assert.deepEqual(f, { frameW: 600, frameH: 450, imgW: 450, imgH: 600 });
    // The turned picture's on-screen size is exactly the frame: nothing cut off, nothing sideways.
    assert.equal(f.imgH, f.frameW);
    assert.equal(f.imgW, f.frameH);
  }
  // A sheet photographed sideways (landscape) turned upright: tall, fitted to the width, scrolls down.
  const up = fit(4000, 3000, 600, 90, 0)!;
  assert.equal(up.frameW, 600);
  assert.equal(up.frameH, 800);
  assert.equal(up.imgH, up.frameW);
});

test("zoom scales the turned picture's frame, so panning covers all of it", () => {
  const f = fit(3000, 4000, 600, 90, ZOOMS.indexOf(2))!;
  assert.deepEqual(f, { frameW: 1200, frameH: 900, imgW: 900, imgH: 1200 });
  const g = fit(3000, 4000, 600, 0, ZOOMS.indexOf(2))!;
  assert.deepEqual(g, { frameW: 1200, frameH: 1600, imgW: 1200, imgH: 1600 });
});

test("no size until both the picture and the viewer have one", () => {
  assert.equal(fit(0, 4000, 600, 0, 0), null);
  assert.equal(fit(3000, 0, 600, 90, 0), null);
  assert.equal(fit(3000, 4000, 0, 90, 0), null);
});

test("R turns right, Shift+R turns left; never while typing or with Ctrl, Cmd or Alt", () => {
  assert.equal(keyAction(key("r"), false), "rotate_right");
  assert.equal(keyAction(key("R", { shiftKey: true }), false), "rotate_left");
  assert.equal(keyAction(key("r"), true), null);
  assert.equal(keyAction(key("r", { ctrlKey: true }), false), null);
  assert.equal(keyAction(key("r", { metaKey: true }), false), null);
  assert.equal(keyAction(key("r", { altKey: true }), false), null);
  assert.equal(keyAction(key("t"), false), null);
});
