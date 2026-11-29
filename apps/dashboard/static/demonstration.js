const el = (id) => document.getElementById(id);
const stateNames = {free: "Wolne", occupied: "Zajęte", unknown: "Nieznane"};
const statusNames = {
  starting: "Przygotowanie odtwarzania",
  loading_frame: "Ładowanie klatki",
  streaming: "Odtwarzanie",
  degraded: "Błąd inferencji",
  eof: "Koniec nagrania",
  stopped: "Zatrzymano",
  error: "Błąd odtwarzania",
  stale: "Dane nieaktualne",
  missing: "Czeka na odtwarzanie",
  disconnected: "Brak aktualnych danych",
};
const reasons = {
  model_conflict: "Konflikt między modelem a detektorem",
  low_confidence: "Niska pewność modelu",
  possible_large_vehicle_occlusion: "Możliwe zasłonięcie",
  vehicle_overlaps_multiple_slots: "Pojazd pokrywa kilka miejsc",
  inference_error: "Błąd inferencji",
  inference_no_success: "Żadna inferencja się nie powiodła",
  inference_repeated_failure: "Powtarzający się błąd inferencji",
  vehicle_assignment_uncertain: "Niejednoznaczne przypisanie pojazdu",
  video_decode_failed: "Błąd dekodowania nagrania",
  video_end_unverified: "Nie udało się potwierdzić końca nagrania",
  model_load_failed: "Błąd ładowania modelu",
};

function slotCard(row) {
  const item = document.createElement("li");
  item.className = "slot";
  const label = document.createElement("strong");
  label.textContent = row.label;
  const body = document.createElement("div");
  const estimate = document.createElement("p");
  estimate.className = `estimate ${row.temporal === "held" ? "held" : row.estimate}`;
  estimate.textContent =
    row.temporal === "held" ? `${stateNames[row.estimate]} · podtrzymane` : stateNames[row.estimate];
  const detail = document.createElement("p");
  detail.className = "detail";
  const detailParts = [`Klatka: ${stateNames[row.raw].toLowerCase()}`];
  if (row.assigned.length)
    detailParts.push(`Przypisanie: ${row.assigned.map((id) => `#${id + 1}`).join(", ")}`);
  if (reasons[row.reason]) detailParts.push(reasons[row.reason]);
  detail.textContent = detailParts.join(" · ");
  body.append(estimate, detail);
  item.append(label, body);
  return item;
}

function render(status, data, decodedImage) {
  const statusLabel = (status === "error" && reasons[data?.reason]) || statusNames[status];
  const rows = decodedImage ? data.slots.map(slotCard) : [];
  el("status").textContent = statusLabel;
  el("status").className = `status ${status}`;
  if (data) {
    el("camera").textContent = data.camera || "Kamera parkingu";
    el("clip").textContent = data.video || "—";
    el("model").textContent = [
      data.backend, data.device, data.detector_profile === "compact" ? "960 px" : null,
    ].filter(Boolean).join(" · ");
  }
  const image = el("frame");
  el("placeholder").hidden = Boolean(decodedImage);
  el("slots-placeholder").hidden = Boolean(decodedImage);
  if (!decodedImage) {
    image.hidden = true;
    image.removeAttribute("src");
    el("placeholder").textContent = statusLabel;
    el("slots").replaceChildren();
    el("pts").textContent = "—";
    return;
  }
  decodedImage.id = image.id;
  decodedImage.alt = image.alt;
  image.replaceWith(decodedImage);
  el("slots").replaceChildren(...rows);
  const t = Math.floor(data.pts_seconds);
  el("pts").textContent = `PTS ${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
}

export function createPresenter({decode, render, now, schedule, cancel}) {
  let latest;
  let pending;
  let visible;
  let terminalRun;
  let resumeSample = false;
  let lastResponseStarted = -Infinity;

  function clearVisible(status, data) {
    if (visible) cancel(visible.timer);
    visible = undefined;
    render(status, data);
  }

  function cancelPending() {
    if (pending) cancel(pending.timer);
    pending = undefined;
  }

  function clear(status, data) {
    cancelPending();
    clearVisible(status, data);
  }

  function suspend() {
    clear("disconnected");
    resumeSample = true;
  }

  async function submit(data, requestStarted) {
    if (requestStarted < lastResponseStarted) return;
    lastResponseStarted = requestStarted;
    if (!data.image_jpeg) {
      resumeSample = false;
      if (["eof", "stopped", "error"].includes(data.status)) terminalRun = data.run_id;
      clear(data.status, data);
      return;
    }
    if (data.run_id === terminalRun) return;
    // The API publishes immutable samples, monotonically increasing within a run.
    if (latest?.run_id === data.run_id && (
      data.pts_seconds < latest.pts_seconds ||
      (data.pts_seconds === latest.pts_seconds && !resumeSample)
    )) return;
    resumeSample = false;
    latest = {run_id: data.run_id, pts_seconds: data.pts_seconds};
    cancelPending();
    // Include HTTP and JSON decoding time in the freshness budget.
    const deadline = requestStarted + data.valid_for_seconds * 1000;
    if (now() >= deadline) {
      clearVisible("stale", data);
      return;
    }
    if (visible?.data.run_id !== data.run_id) clearVisible("loading_frame", data);
    const candidate = {data};
    pending = candidate;
    const expireCandidate = () => {
      if (pending !== candidate) return;
      cancelPending();
      if (!visible) clearVisible("stale", data);
    };
    candidate.timer = schedule(expireCandidate, deadline - now());
    try {
      const image = await decode(data.image_jpeg);
      if (pending !== candidate) return;
      if (now() >= deadline) {
        expireCandidate();
        return;
      }
      render(data.status, data, image);
      cancelPending();
      if (visible) cancel(visible.timer);
      visible = candidate;
      candidate.timer = schedule(() => {
        if (visible === candidate) clearVisible("stale", data);
      }, deadline - now());
    } catch {
      if (pending === candidate) clear("disconnected", data);
    }
  }

  return {clear, submit, suspend};
}

async function decode(encoded) {
  const image = new Image();
  image.src = `data:image/jpeg;base64,${encoded}`;
  await image.decode();
  return image;
}

function start() {
  const presenter = createPresenter({
    decode,
    render,
    now: () => performance.now(),
    schedule: setTimeout,
    cancel: clearTimeout,
  });
  let visibilityEpoch = 0;

  async function poll() {
    const epoch = visibilityEpoch;
    const requestStarted = performance.now();
    try {
      if (document.hidden) return;
      const response = await fetch("/api/v1/demonstration", {
        signal: AbortSignal.timeout(2500), cache: "no-store",
      });
      if (response.status === 404) {
        if (epoch === visibilityEpoch) presenter.clear("missing");
      } else {
        if (!response.ok) throw new Error("Unavailable");
        const data = await response.json();
        if (epoch === visibilityEpoch) void presenter.submit(data, requestStarted);
      }
    } catch {
      if (epoch === visibilityEpoch) presenter.clear("disconnected");
    } finally {
      // At most one request is in flight. Decode runs separately so a newer
      // response or a terminal status can invalidate a pending image immediately.
      setTimeout(poll, document.hidden ? 1500 : 600);
    }
  }

  document.addEventListener("visibilitychange", () => {
    visibilityEpoch += 1;
    if (document.hidden) presenter.suspend();
  });
  void poll();
}

if (typeof document !== "undefined") start();
