const $ = id => document.getElementById(id);
const canvas = $("heatmap");
const ctx = canvas.getContext("2d");
const raster = document.createElement("canvas");
raster.width = 512;
raster.height = 32;
const rasterCtx = raster.getContext("2d");
const colors = [[16,13,45], [82,32,110], [169,47,97], [233,108,74], [255,209,132], [252,245,194]];
const phases = {
  idle: "就绪，可以开始测量",
  connecting: "正在打开串口",
  priming: "正在进行首轮预采集",
  capturing: "正在采集并读取上一帧，等待 FFT 和 CFAR",
  receiving: "正在接收功率图，完整接收后刷新",
  complete: "本次测量完成",
  stopped: "连续测量已停止",
};
let frame;
let selected = -1;
let bounds;
let transportError = "";
let stopPending = false;
let updating = false;

function db(power) { return 10 * Math.log10(Math.max(1, power)); }

function paint() {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  bounds = { x: 39, y: 9, w: w - 54, h: h - 42 };
  const { x, y, w: width, h: height } = bounds;
  ctx.fillStyle = "#0c1521";
  ctx.fillRect(x, y, width, height);
  if (frame) {
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(raster, x, y, width, height);
  }
  ctx.strokeStyle = "#b5c8e03c";
  ctx.fillStyle = "#bacbdd";
  ctx.font = "11px ui-monospace, monospace";
  ctx.lineWidth = 1;
  ctx.textAlign = "center";
  for (const bin of [0, 128, 256, 384, 511]) {
    const gx = x + (bin + .5) / 512 * width;
    ctx.beginPath();
    ctx.moveTo(gx, y);
    ctx.lineTo(gx, y + height);
    ctx.stroke();
    ctx.fillText(bin, gx, y + height + 16);
  }
  ctx.textAlign = "right";
  for (const doppler of [-16, -8, 0, 8, 15]) {
    const gy = y + (15.5 - doppler) / 32 * height;
    ctx.beginPath();
    ctx.moveTo(x, gy);
    ctx.lineTo(x + width, gy);
    ctx.stroke();
    ctx.fillText(doppler, x - 6, gy + 4);
  }
  ctx.strokeRect(x, y, width, height);
  if (frame && $("overlay").checked) {
    for (const [i, p] of frame.points.entries()) {
      const px = x + (p.range_bin + .5) / 512 * width;
      const py = y + (15.5 - p.doppler_bin) / 32 * height;
      ctx.beginPath();
      ctx.arc(px, py, i === selected ? 7 : 4, 0, 2 * Math.PI);
      ctx.strokeStyle = i === selected ? "#fff" : "#95f1ff";
      ctx.lineWidth = i === selected ? 2 : 1.6;
      ctx.stroke();
    }
  }
}

function showFrame(next) {
  frame = next;
  selected = -1;
  $("empty").hidden = true;
  $("sequence").textContent = frame.frame_seq;
  $("beam").textContent = frame.beam_id + " / " + frame.nominal_beam_deg + "°";
  $("hits").textContent = frame.hits;
  $("elapsed").textContent = frame.elapsed_s.toFixed(1) + " s";
  const maxDb = Math.max(1, db(Math.max(...frame.power)));
  const floor = Math.max(0, maxDb - 42);
  $("frame-time").textContent = "接收于 " + new Date(frame.received_at).toLocaleTimeString();
  $("cursor").textContent = "色阶 " + floor.toFixed(0) + "–" + maxDb.toFixed(0) + " dB（相对 1 code²）";
  const pixels = rasterCtx.createImageData(512, 32);
  for (let row = 0; row < 32; row++) {
    const sourceRow = (15 - row + 32) % 32;
    for (let col = 0; col < 512; col++) {
      const level = Math.max(0, (db(frame.power[sourceRow * 512 + col]) - floor) / (maxDb - floor)) * 5;
      const index = Math.min(4, Math.floor(level));
      const fraction = level - index;
      const offset = 4 * (row * 512 + col);
      for (let channel = 0; channel < 3; channel++) {
        pixels.data[offset + channel] = colors[index][channel] * (1 - fraction) + colors[index + 1][channel] * fraction;
      }
      pixels.data[offset + 3] = 255;
    }
  }
  rasterCtx.putImageData(pixels, 0, 0);
  const rows = $("points");
  rows.replaceChildren();
  if (!frame.points.length) {
    const cell = rows.insertRow().insertCell();
    cell.colSpan = 3;
    cell.className = "no-data";
    cell.textContent = "本帧无检测点";
  }
  frame.points.forEach((point, i) => {
    const row = rows.insertRow();
    row.dataset.point = i;
    row.tabIndex = 0;
    for (const value of [point.range_bin, point.doppler_bin, point.power]) row.insertCell().textContent = value;
    const select = () => {
      rows.querySelector(".selected")?.classList.remove("selected");
      selected = i;
      row.classList.add("selected");
      $("overlay").checked = true;
      paint();
    };
    row.addEventListener("click", select);
    row.addEventListener("keydown", event => {
      if (event.key === "Enter") select();
    });
  });
  paint();
}

async function api(path, method = "GET") {
  const response = await fetch("/api/" + path, { method });
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    throw new Error(result.error || "本地服务返回 " + response.status);
  }
  return response.json();
}

function showState(state) {
  if (!state.running) stopPending = false;
  const error = transportError || state.error;
  $("connection").classList.toggle("online", !transportError);
  $("connection").lastChild.textContent = transportError ? "本地服务已断开" : state.port + " · 本地服务";
  $("status").textContent = error || (stopPending ? "停止请求已提交，等待当前帧结束" : phases[state.phase] || "等待测量");
  $("status").classList.toggle("error", Boolean(error));
  $("start").disabled = state.running || Boolean(transportError);
  $("stop").disabled = !state.running || stopPending;
  $("continuous").disabled = state.running;
}

async function poll() {
  if (updating) return;
  updating = true;
  try {
    const state = await api("state");
    transportError = "";
    if (state.frame_count && state.frame_count !== frame?.revision) showFrame(await api("frame"));
    showState(state);
  } catch (error) {
    transportError = "无法连接本地测量服务。";
    showState({ running: false });
  } finally {
    updating = false;
  }
}

$("start").addEventListener("click", async () => {
  $("start").disabled = true;
  try {
    showState(await api($("continuous").checked ? "continuous" : "measure", "POST"));
  } catch (error) {
    $("status").textContent = error.message;
  }
  await poll();
});
$("stop").addEventListener("click", async () => {
  stopPending = true;
  $("stop").disabled = true;
  try {
    await api("stop", "POST");
  } catch (error) {
    stopPending = false;
    $("status").textContent = error.message;
  }
  await poll();
});
$("overlay").addEventListener("change", paint);
canvas.addEventListener("pointermove", event => {
  if (!frame || !bounds) return;
  const r = Math.floor((event.offsetX - bounds.x) / bounds.w * 512);
  const row = Math.floor((event.offsetY - bounds.y) / bounds.h * 32);
  if (r < 0 || r >= 512 || row < 0 || row >= 32) return;
  const d = 15 - row;
  const power = frame.power[(d + 32) % 32 * 512 + r];
  $("cursor").textContent = "距离 " + r + " · 多普勒 " + d + " · 功率 " + power + "（" + db(power).toFixed(1) + " dB）";
});
new ResizeObserver(paint).observe(canvas);
poll();
setInterval(poll, 700);
