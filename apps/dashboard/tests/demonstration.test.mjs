import assert from "node:assert/strict";
import {test} from "node:test";
import {createPresenter} from "../static/demonstration.js";

function playback() {
  let clock = 0;
  const timers = new Map();
  const images = new Map();
  const shown = [];
  const presenter = createPresenter({
    decode: (image) => new Promise((resolve) => images.set(image, resolve)),
    render: (status, data, image) => shown.push([status, data?.run_id, image]),
    now: () => clock,
    schedule: (callback, delay) => {
      const id = Symbol();
      timers.set(id, {at: clock + delay, callback});
      return id;
    },
    cancel: (id) => timers.delete(id),
  });
  return {
    ...presenter,
    shown,
    decoded: (image) => images.get(image)(image),
    tick(to) {
      clock = to;
      for (const [id, item] of timers) {
        if (item.at <= to) {
          timers.delete(id);
          item.callback();
        }
      }
    },
  };
}

const sample = (run, pts, valid = 8) => ({
  run_id: run,
  pts_seconds: pts,
  status: "streaming",
  image_jpeg: `${run}/${pts}`,
  valid_for_seconds: valid,
});

test("commits only the most recent decoded sample despite late HTTP and image completions", async () => {
  const view = playback();
  const first = view.submit(sample("first", 1), 0);
  assert.deepEqual(view.shown.at(-1), ["loading_frame", "first", undefined]);
  view.tick(100);
  const second = view.submit(sample("first", 2), 100);
  await view.submit(sample("late-response", 1), 50);
  view.decoded("first/2");
  await second;
  view.decoded("first/1");
  await first;
  assert.deepEqual(view.shown.filter((row) => row[2]), [["streaming", "first", "first/2"]]);
});

test("new run withdraws the last visible image and invalidates a decoder from the old run", async () => {
  const view = playback();
  const visible = view.submit(sample("old", 1), 0);
  view.decoded("old/1");
  await visible;
  const pending = view.submit(sample("old", 2), 0);
  const restart = view.submit(sample("new", 0), 0);
  assert.deepEqual(view.shown.at(-1), ["loading_frame", "new", undefined]);
  view.decoded("old/2");
  await pending;
  assert.deepEqual(view.shown.at(-1), ["loading_frame", "new", undefined]);
  view.decoded("new/0");
  await restart;
  assert.deepEqual(view.shown.at(-1), ["streaming", "new", "new/0"]);
});

test("the HTTP delay and image decode count toward one expiry deadline", async () => {
  const view = playback();
  view.tick(800);
  const wait = view.submit(sample("run", 1, 1), 0);
  view.tick(1000);
  view.decoded("run/1");
  await wait;
  assert.deepEqual(view.shown.at(-1), ["stale", "run", undefined]);
  await view.submit(sample("run", 1), 1000);
  assert.equal(view.shown.length, 2);
  await view.submit(sample("run", 2, 0.5), 0);
  assert.equal(view.shown.length, 2);
});

for (const status of ["eof", "stopped", "error", "stale"]) {
  test(`${status} cancels pending decode and clears visible data`, async () => {
    const view = playback();
    const first = view.submit(sample("run", 1), 0);
    view.decoded("run/1");
    await first;
    const late = view.submit(sample("run", 2), 0);
    await view.submit({status, run_id: "run"}, 0);
    view.decoded("run/2");
    await late;
    assert.deepEqual(view.shown.at(-1), [status, "run", undefined]);
    if (status !== "stale") {
      await view.submit(sample("run", 3), 1);
      assert.deepEqual(view.shown.at(-1), [status, "run", undefined]);
    }
  });
}

test("expiry of a visible sample keeps a newer still-valid decode pending", async () => {
  const view = playback();
  const first = view.submit(sample("run", 1, 2), 0);
  view.decoded("run/1");
  await first;
  view.tick(1500);
  const next = view.submit(sample("run", 2), 1500);
  view.tick(2000);
  assert.deepEqual(view.shown.at(-1), ["stale", "run", undefined]);
  view.decoded("run/2");
  await next;
  assert.deepEqual(view.shown.at(-1), ["streaming", "run", "run/2"]);
});

test("after suspension the same still-valid sample can be fetched and shown again", async () => {
  const view = playback();
  const first = view.submit(sample("run", 5), 0);
  view.decoded("run/5");
  await first;

  view.tick(1200);
  view.suspend();
  assert.deepEqual(view.shown.at(-1), ["disconnected", undefined, undefined]);
  await view.submit(sample("run", 4), 1200);
  assert.deepEqual(view.shown.at(-1), ["disconnected", undefined, undefined]);

  const restored = view.submit(sample("run", 5, 6.8), 1200);
  view.decoded("run/5");
  await restored;
  assert.deepEqual(view.shown.at(-1), ["streaming", "run", "run/5"]);
  view.tick(8000);
  assert.deepEqual(view.shown.at(-1), ["stale", "run", undefined]);
});

test("restoring a sample cannot revive a cancelled decoder or an expired response", async () => {
  const view = playback();
  const first = view.submit(sample("run", 8), 0);
  view.tick(700);
  view.suspend();
  view.decoded("run/8");
  await first;
  assert.deepEqual(view.shown.at(-1), ["disconnected", undefined, undefined]);

  view.tick(1000);
  await view.submit(sample("run", 8, 0.3), 700);
  assert.deepEqual(view.shown.at(-1), ["stale", "run", undefined]);
});

for (const status of ["eof", "stopped", "error"]) {
  test(`suspending after ${status} cannot restore a sample from its run`, async () => {
    const view = playback();
    const first = view.submit(sample("run", 5), 0);
    view.decoded("run/5");
    await first;
    await view.submit({status, run_id: "run"}, 0);
    view.suspend();
    await view.submit(sample("run", 5), 10);
    assert.deepEqual(view.shown.at(-1), ["disconnected", undefined, undefined]);
  });
}
