"use strict";
/* netloom v5 shell (M1) — canvas-first skeleton: sliding panels, status bar,
   command palette scaffold. All data comes from the existing endpoints (the
   status.json poll); real panes and the canvas engine land in M2–M5. */

var $ = function (sel, root) { return (root || document).querySelector(sel); };

// ---- status poll (existing endpoint; keys per netloom.py docstring) -----

var STATUS_URL = "/status.json";
var POLL_MS = 2000;

var state = {
  project: "—",
  stage: "—",
  live: false,
  view: "sch",
  zoom: 1.0            // client-side pane zoom; canvas zoom lands in M3
};

function stageText(stage) {
  if (!stage || typeof stage !== "object") return "—";
  var name = stage.name || "";
  return stage.n != null ? stage.n + "/6 " + name : (name || "—");
}

function applyStatus(st) {
  state.project = st.project || (st.empty ? "no project" : "—");
  state.stage = stageText(st.stage);
  $("#project-name").textContent = state.project;
  $("#sb-stage").textContent = state.stage;
  $("#chip-text").textContent = state.live ? "live" : "connecting";
}

function setLive(ok) {
  state.live = ok;
  var cls = ok ? "dot live" : "dot down";
  $("#sb-dot").className = cls;
  $("#chip-dot").className = cls;
  $("#sb-live").textContent = ok ? "live" : "offline";
  $("#chip-text").textContent = ok ? state.stage : "offline";
}

function poll() {
  fetch(STATUS_URL, { cache: "no-store" })
    .then(function (res) {
      if (!res.ok) throw new Error("http " + res.status);
      return res.json();
    })
    .then(function (st) {
      applyStatus(st);
      setLive(true);
      Chat.render(st);
      Sheet.render(st);
    })
    .catch(function () { setLive(false); });
}

// ---- command registry (palette) -----------------------------------------

var commands = [];

function registerCommand(id, title, hint, run) {
  commands.push({ id: id, title: title, hint: hint || "", run: run });
}

function flash(text) {
  var el = $("#sb-note");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(flash._t);
  flash._t = setTimeout(function () {
    el.classList.remove("show");
    setTimeout(function () { el.textContent = ""; }, 300);
  }, 2400);
}

registerCommand("refresh", "Refresh status", "re-poll status.json", function () {
  poll();
  flash("status refreshed");
});
registerCommand("drawer.left", "Open project files", "left drawer", function () {
  toggleDrawer("left", true);
});
registerCommand("run.drc", "Run DRC", "POST /run drc → sheet RUNS", function () {
  fetch("/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tool: "drc" })
  }).then(function (r) { return r.json(); })
    .then(function (out) {
      flash(out.ok ? "DRC started" : "DRC refused: " + (out.reason || "error"));
      if (out.ok) toggleSheet(true);
    })
    .catch(function () { flash("DRC failed"); });
});

// ---- command palette (Cmd-K / Ctrl-K) -----------------------------------

var pal = { open: false, items: [], sel: 0 };

function palRender() {
  var q = $("#pal-input").value.trim().toLowerCase();
  pal.items = commands.filter(function (c) {
    return !q || (c.title + " " + c.id + " " + c.hint).toLowerCase().indexOf(q) >= 0;
  });
  if (pal.sel >= pal.items.length) pal.sel = 0;
  var ul = $("#pal-list");
  ul.textContent = "";
  if (!pal.items.length) {
    var li = document.createElement("li");
    li.className = "empty";
    li.textContent = "no matching command";
    ul.appendChild(li);
    return;
  }
  pal.items.forEach(function (c, i) {
    var li = document.createElement("li");
    if (i === pal.sel) li.className = "sel";
    var t = document.createElement("span");
    t.className = "t";
    t.textContent = c.title;
    var h = document.createElement("span");
    h.className = "h";
    h.textContent = c.hint;
    li.appendChild(t);
    li.appendChild(h);
    li.addEventListener("click", function () { palRun(i); });
    li.addEventListener("mousemove", function () {
      if (pal.sel !== i) { pal.sel = i; palRender(); }
    });
    ul.appendChild(li);
  });
}

function palRun(i) {
  var c = pal.items[i];
  palClose();
  if (c) c.run();
}

function palOpen() {
  pal.open = true;
  pal.sel = 0;
  $("#palette").hidden = false;
  var input = $("#pal-input");
  input.value = "";
  palRender();
  input.focus();
}

function palClose() {
  pal.open = false;
  $("#palette").hidden = true;
}

function palToggle() {
  if (pal.open) palClose(); else palOpen();
}

// ---- drawers + bottom sheet ---------------------------------------------

function toggleDrawer(side, want) {
  var el = side === "left" ? $("#drawer-left") : $("#drawer-right");
  var btn = side === "left" ? $("#toggle-left") : $("#toggle-right");
  var open = want != null ? want : !el.classList.contains("open");
  el.classList.toggle("open", open);
  el.setAttribute("aria-hidden", open ? "false" : "true");
  btn.setAttribute("aria-expanded", open ? "true" : "false");
  if (side === "left" && open) Files.load();
}

function toggleSheet(want) {
  var el = $("#sheet");
  var open = want != null ? want : !el.classList.contains("open");
  el.classList.toggle("open", open);
  el.setAttribute("aria-hidden", open ? "false" : "true");
  $("#toggle-sheet").setAttribute("aria-expanded", open ? "true" : "false");
}

function closePanels() {
  toggleDrawer("left", false);
  toggleDrawer("right", false);
  toggleSheet(false);
  Wizards.close();
}

// ---- view switcher ------------------------------------------------------

var VIEW_SUB = {
  sch: "Schematic",
  pcb: "Layout",
  bom: "BOM",
  p3d: "3D"
};

function setView(view) {
  if (!VIEW_SUB[view]) return;
  state.view = view;
  Array.prototype.forEach.call($("#view-switch").children, function (btn) {
    btn.classList.toggle("sel", btn.dataset.view === view);
  });
  $("#canvas-sub").textContent = VIEW_SUB[view];
  if (location.hash.replace("#", "") !== view) {
    history.replaceState(null, "", "#" + view);
  }
  Ed.onView(view);
}

// ---- canvas edit overlays (M3): model-backed PCB + schematic editing ----- //
// Geometry comes from GET /model-items; every gesture applies through one
// POST /model-edit (single write-back per gesture) and then re-fetches the
// model state. Undo/redo run on the server ledger, so Ctrl+Z / Ctrl+Shift+Z
// survive page reloads.

var Ed = (function () {
  var ITEMS_URL = "/model-items";
  var EDIT_URL = "/model-edit";
  var GRID = { pcb: 0.25, sch: 1.27 };   // mm snap lattices per view
  var HIT_PX = 7;
  var SYMBOL_W = 7.62, SYMBOL_H = 6.35;  // sch symbol body box (mm)
  var COL = {
    grid: "rgba(255,255,255,.05)",
    fc: "#c96b63", bc: "#68b06c", pad: "#c9a86d", via: "#b9a984",
    wire: "#57b87f", sym: "#7ab0f5", label: "#d0b46a", text: "#7c828c",
    sel: "#7ab0f5"
  };

  var data = { pcb: null, sch: null };   // last /model-items payload per view
  var view = { s: 6, ox: 0, oy: 0, fitted: { pcb: false, sch: false } };
  var sel = [];                          // selected uuids
  var mode = "select";                   // select | route | via | label | power
  var route = [];                        // pending waypoints (mm)
  var drag = null;                       // active gesture
  var canvas, ctx, dpr = 1;

  function kind() { return state.view === "pcb" ? "pcb" : "sch"; }
  function cur() { return data[kind()]; }
  function grid() { return GRID[kind()]; }

  // ---- coordinates + geometry ------------------------------------------ //

  function toWorld(px, py) {
    return [(px - view.ox) / view.s, (py - view.oy) / view.s];
  }

  function toPx(p) {
    return [p[0] * view.s + view.ox, p[1] * view.s + view.oy];
  }

  function eventWorld(e) {
    var r = canvas.getBoundingClientRect();
    return toWorld(e.clientX - r.left, e.clientY - r.top);
  }

  function snap(p) {
    var g = grid();
    return [Math.round(p[0] / g) * g, Math.round(p[1] / g) * g];
  }

  function constrain45(anchor, target) {
    var dx = target[0] - anchor[0], dy = target[1] - anchor[1];
    var len = Math.sqrt(dx * dx + dy * dy);
    if (!len) return [anchor[0], anchor[1]];
    var step = Math.PI / 4;
    var q = Math.round(Math.atan2(dy, dx) / step) * step;
    return [anchor[0] + Math.cos(q) * len, anchor[1] + Math.sin(q) * len];
  }

  function distSeg(p, a, b) {
    var vx = b[0] - a[0], vy = b[1] - a[1];
    var wx = p[0] - a[0], wy = p[1] - a[1];
    var L = vx * vx + vy * vy;
    var t = L ? Math.max(0, Math.min(1, (wx * vx + wy * vy) / L)) : 0;
    var dx = p[0] - (a[0] + t * vx), dy = p[1] - (a[1] + t * vy);
    return Math.sqrt(dx * dx + dy * dy);
  }

  function samePt(a, b) {
    return !!a && !!b && Math.abs(a[0] - b[0]) < 1e-9 && Math.abs(a[1] - b[1]) < 1e-9;
  }

  function offOf(uuid) {
    return drag && drag.type === "move" && drag.delta &&
           drag.ids.indexOf(uuid) >= 0 ? drag.delta : [0, 0];
  }

  function segEnds(seg) {
    var a = seg.start, b = seg.end;
    if (drag && drag.type === "end" && drag.uuid === seg.uuid && drag.ghost) {
      if (drag.which === "start") a = drag.ghost; else b = drag.ghost;
    }
    var off = offOf(seg.uuid);
    return [[a[0] + off[0], a[1] + off[1]], [b[0] + off[0], b[1] + off[1]]];
  }

  function bounds() {
    var c = cur(), lo = null, hi = null;
    function add(x, y) {
      if (lo === null) { lo = [x, y]; hi = [x, y]; return; }
      lo[0] = Math.min(lo[0], x); lo[1] = Math.min(lo[1], y);
      hi[0] = Math.max(hi[0], x); hi[1] = Math.max(hi[1], y);
    }
    if (!c) return null;
    var it = c.items;
    (it.segments || []).forEach(function (s) {
      add(s.start[0], s.start[1]); add(s.end[0], s.end[1]);
    });
    (it.vias || []).forEach(function (v) { add(v.at[0], v.at[1]); });
    (it.pads || []).forEach(function (p) {
      add(p.bbox[0], p.bbox[1]); add(p.bbox[2], p.bbox[3]);
    });
    (it.wires || []).forEach(function (w) {
      w.points.forEach(function (p) { add(p[0], p[1]); });
    });
    (it.symbols || []).forEach(function (s) {
      add(s.at[0] - SYMBOL_W, s.at[1] - SYMBOL_H);
      add(s.at[0] + SYMBOL_W, s.at[1] + SYMBOL_H);
    });
    (it.labels || []).forEach(function (l) { add(l.at[0], l.at[1]); });
    if (lo === null) return null;
    return { x: lo[0], y: lo[1], w: hi[0] - lo[0], h: hi[1] - lo[1] };
  }

  function fit() {
    var b = bounds();
    if (!b || !canvas.clientWidth) return;
    var W = canvas.clientWidth, H = canvas.clientHeight, m = 48;
    var s = Math.min((W - 2 * m) / Math.max(b.w, 1), (H - 2 * m) / Math.max(b.h, 1));
    view.s = Math.max(0.5, Math.min(s, 60));
    view.ox = W / 2 - (b.x + b.w / 2) * view.s;
    view.oy = H / 2 - (b.y + b.h / 2) * view.s;
  }

  // ---- rendering -------------------------------------------------------- //

  function render() {
    if (!canvas) return;
    var W = canvas.clientWidth, H = canvas.clientHeight;
    var w = Math.round(W * dpr), h = Math.round(H * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w; canvas.height = h;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!cur()) return;
    drawGrid(W, H);
    if (kind() === "pcb") drawPcb(); else drawSch();
    drawRoute();
  }

  function drawGrid(W, H) {
    var g = grid();
    while (g * view.s < 7) g *= 2;
    var x0 = Math.ceil((-view.ox / view.s) / g) * g;
    var y0 = Math.ceil((-view.oy / view.s) / g) * g;
    ctx.fillStyle = COL.grid;
    for (var x = x0; x * view.s + view.ox < W; x += g) {
      for (var y = y0; y * view.s + view.oy < H; y += g) {
        ctx.fillRect(x * view.s + view.ox - 0.5, y * view.s + view.oy - 0.5, 1, 1);
      }
    }
  }

  function layerColor(layers, fallback) {
    var f = (layers || []).indexOf("F.Cu") >= 0;
    var b = (layers || []).indexOf("B.Cu") >= 0;
    if (f && b) return COL.via;
    if (f) return COL.fc;
    if (b) return COL.bc;
    return fallback;
  }

  function drawPcb() {
    var it = cur().items, s = view.s;
    (it.pads || []).forEach(function (p) {
      var off = offOf(p.uuid), pos = toPx([p.at[0] + off[0], p.at[1] + off[1]]);
      var w = p.size[0] * s, h = p.size[1] * s;
      ctx.save();
      ctx.translate(pos[0], pos[1]);
      ctx.rotate((p.rot || 0) * Math.PI / 180);
      ctx.fillStyle = layerColor(p.layers, COL.pad);
      if (p.shape === "circle") {
        ctx.beginPath();
        ctx.arc(0, 0, Math.max(w, h) / 2, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.fillRect(-w / 2, -h / 2, w, h);
      }
      ctx.restore();
    });
    (it.segments || []).forEach(function (seg) {
      var ends = segEnds(seg), a = toPx(ends[0]), b = toPx(ends[1]);
      var on = sel.indexOf(seg.uuid) >= 0;
      ctx.strokeStyle = on ? COL.sel : layerColor([seg.layer], COL.fc);
      ctx.lineWidth = Math.max((seg.width || 0.25) * s, 1);
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
      ctx.stroke();
      if (on) {
        ctx.fillStyle = COL.sel;
        [a, b].forEach(function (q) {
          ctx.fillRect(q[0] - 3, q[1] - 3, 6, 6);
        });
      }
    });
    (it.vias || []).forEach(function (v) {
      var off = offOf(v.uuid), pos = toPx([v.at[0] + off[0], v.at[1] + off[1]]);
      var r = Math.max((v.size || 0.8) * s / 2, 2);
      var on = sel.indexOf(v.uuid) >= 0;
      ctx.fillStyle = on ? COL.sel : COL.via;
      ctx.beginPath();
      ctx.arc(pos[0], pos[1], r, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#0b0d11";
      ctx.beginPath();
      ctx.arc(pos[0], pos[1], Math.max((v.drill || 0.4) * s / 2, 1), 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.font = "10px ui-monospace, Menlo, monospace";
    ctx.fillStyle = COL.text;
    (cur().footprints || []).forEach(function (f) {
      var pos = toPx(f.at);
      ctx.fillText(f.reference || "", pos[0] + 4, pos[1] - 4);
    });
  }

  function drawSch() {
    var it = cur().items;
    (it.wires || []).forEach(function (w) {
      var on = sel.indexOf(w.uuid) >= 0;
      var off = offOf(w.uuid);
      ctx.strokeStyle = on ? COL.sel : COL.wire;
      ctx.lineWidth = on ? 2.5 : 1.8;
      ctx.beginPath();
      w.points.forEach(function (p, i) {
        var q = toPx([p[0] + off[0], p[1] + off[1]]);
        if (i === 0) ctx.moveTo(q[0], q[1]); else ctx.lineTo(q[0], q[1]);
      });
      ctx.stroke();
    });
    (it.symbols || []).forEach(function (sym) {
      var off = offOf(sym.uuid);
      var pos = toPx([sym.at[0] + off[0], sym.at[1] + off[1]]);
      var w = SYMBOL_W * view.s, h = SYMBOL_H * view.s;
      var power = (sym.lib_id || "").indexOf("power:") === 0;
      var on = sel.indexOf(sym.uuid) >= 0;
      ctx.strokeStyle = on ? COL.sel : COL.sym;
      ctx.lineWidth = on ? 2 : 1.2;
      if (power) {
        ctx.beginPath();
        ctx.moveTo(pos[0] - 8, pos[1] - 4);
        ctx.lineTo(pos[0] + 8, pos[1] - 4);
        ctx.stroke();
        ctx.fillStyle = on ? COL.sel : COL.sym;
        ctx.font = "10px ui-monospace, Menlo, monospace";
        ctx.fillText(sym.value || "", pos[0] - 12, pos[1] - 8);
      } else {
        ctx.fillStyle = "rgba(122,176,245,.08)";
        ctx.fillRect(pos[0] - w / 2, pos[1] - h / 2, w, h);
        ctx.strokeRect(pos[0] - w / 2, pos[1] - h / 2, w, h);
        ctx.fillStyle = on ? COL.sel : COL.text;
        ctx.font = "10px ui-monospace, Menlo, monospace";
        ctx.fillText(sym.reference || "", pos[0] - w / 2, pos[1] - h / 2 - 4);
        ctx.fillStyle = COL.text;
        ctx.font = "9px ui-monospace, Menlo, monospace";
        ctx.fillText(sym.value || "", pos[0] - w / 2, pos[1] + h / 2 + 10);
      }
    });
    (it.labels || []).forEach(function (l) {
      var off = offOf(l.uuid);
      var pos = toPx([l.at[0] + off[0], l.at[1] + off[1]]);
      var on = sel.indexOf(l.uuid) >= 0;
      ctx.fillStyle = on ? COL.sel : COL.label;
      ctx.font = "11px ui-monospace, Menlo, monospace";
      ctx.fillText(l.text || "", pos[0] + 4, pos[1] - 4);
      ctx.fillRect(pos[0] - 1.5, pos[1] - 1.5, 3, 3);
    });
    (it.no_connects || []).forEach(function (n) {
      var pos = toPx(n.at);
      ctx.strokeStyle = COL.text;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(pos[0] - 3, pos[1] - 3);
      ctx.lineTo(pos[0] + 3, pos[1] + 3);
      ctx.moveTo(pos[0] + 3, pos[1] - 3);
      ctx.lineTo(pos[0] - 3, pos[1] + 3);
      ctx.stroke();
    });
  }

  function drawRoute() {
    if (!route.length) return;
    var pts = route.slice();
    if (drag && drag.ghost) pts.push(drag.ghost);
    ctx.strokeStyle = COL.sel;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    pts.forEach(function (p, i) {
      var q = toPx(p);
      if (i === 0) ctx.moveTo(q[0], q[1]); else ctx.lineTo(q[0], q[1]);
    });
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = COL.sel;
    route.forEach(function (p) {
      var q = toPx(p);
      ctx.fillRect(q[0] - 2.5, q[1] - 2.5, 5, 5);
    });
  }

  // ---- hit testing ------------------------------------------------------ //

  function pick(w) {
    var tol = HIT_PX / view.s, it = cur().items, i, hit = null;
    if (kind() === "pcb") {
      for (i = 0; i < (it.segments || []).length; i++) {
        var seg = it.segments[i], ends = segEnds(seg);
        var d0 = Math.sqrt(Math.pow(w[0] - ends[0][0], 2) +
                           Math.pow(w[1] - ends[0][1], 2));
        var d1 = Math.sqrt(Math.pow(w[0] - ends[1][0], 2) +
                           Math.pow(w[1] - ends[1][1], 2));
        if (d0 < tol) return { uuid: seg.uuid, end: "start", other: ends[1] };
        if (d1 < tol) return { uuid: seg.uuid, end: "end", other: ends[0] };
      }
      for (i = 0; i < (it.segments || []).length; i++) {
        var s2 = it.segments[i], e2 = segEnds(s2);
        if (distSeg(w, e2[0], e2[1]) < (s2.width || 0.25) / 2 + tol) {
          hit = { uuid: s2.uuid };
        }
      }
      if (hit) return hit;
      for (i = 0; i < (it.vias || []).length; i++) {
        var v = it.vias[i], off = offOf(v.uuid);
        var d = Math.sqrt(Math.pow(w[0] - v.at[0] - off[0], 2) +
                          Math.pow(w[1] - v.at[1] - off[1], 2));
        if (d < (v.size || 0.8) / 2 + tol) return { uuid: v.uuid };
      }
      return null;
    }
    for (i = 0; i < (it.labels || []).length; i++) {
      var l = it.labels[i], lo = offOf(l.uuid);
      if (Math.abs(w[0] - l.at[0] - lo[0]) < 4 + tol &&
          Math.abs(w[1] - l.at[1] - lo[1]) < 3 + tol) {
        return { uuid: l.uuid };
      }
    }
    for (i = 0; i < (it.symbols || []).length; i++) {
      var sym = it.symbols[i], so = offOf(sym.uuid);
      if (Math.abs(w[0] - sym.at[0] - so[0]) < SYMBOL_W / 2 + tol &&
          Math.abs(w[1] - sym.at[1] - so[1]) < SYMBOL_H / 2 + tol) {
        return { uuid: sym.uuid, symbol: true };
      }
    }
    for (i = 0; i < (it.wires || []).length; i++) {
      var wire = it.wires[i], wo = offOf(wire.uuid);
      for (var j = 1; j < wire.points.length; j++) {
        var a = [wire.points[j - 1][0] + wo[0], wire.points[j - 1][1] + wo[1]];
        var b = [wire.points[j][0] + wo[0], wire.points[j][1] + wo[1]];
        if (distSeg(w, a, b) < tol) return { uuid: wire.uuid };
      }
    }
    return null;
  }

  // ---- gestures --------------------------------------------------------- //

  function onMouseDown(e) {
    if (e.button !== 0 || !cur()) return;
    var w = eventWorld(e);
    if (mode === "route") {
      pushWaypoint(w);
      return;
    }
    if (mode === "via") {
      send("add-via", { at: snap(w) });
      return;
    }
    if (mode === "label") {
      send("add-label", { text: $("#ed-text").value.trim() || "NET", at: snap(w) });
      return;
    }
    if (mode === "power") {
      send("add-power", { name: $("#ed-text").value.trim() || "GND", at: snap(w) });
      return;
    }
    var hit = pick(w);
    if (hit) {
      if (e.shiftKey) {
        var at = sel.indexOf(hit.uuid);
        if (at >= 0) sel.splice(at, 1); else sel.push(hit.uuid);
      } else if (sel.indexOf(hit.uuid) < 0) {
        sel = [hit.uuid];
      }
      if (hit.end) {
        drag = { type: "end", uuid: hit.uuid, which: hit.end,
                 other: hit.other, moved: false, ghost: snap(w) };
      } else if (draggable(hit.uuid)) {
        drag = { type: "move", ids: sel.filter(draggable), start: w,
                 moved: false, delta: [0, 0] };
      } else {
        drag = null;
      }
    } else {
      if (!e.shiftKey) sel = [];
      drag = { type: "pan", sx: e.clientX, sy: e.clientY,
               ox: view.ox, oy: view.oy, moved: false };
    }
    render();
  }

  function draggable(uuid) {
    var it = cur().items;
    if (kind() === "pcb") {
      return (it.segments || []).some(function (s) { return s.uuid === uuid; }) ||
             (it.vias || []).some(function (v) { return v.uuid === uuid; });
    }
    return (it.symbols || []).some(function (s) { return s.uuid === uuid; });
  }

  function onMouseMove(e) {
    if (!cur()) return;
    var w = eventWorld(e);
    if (drag && drag.type === "end") {
      drag.ghost = snap(constrain45(drag.other, w));
      drag.moved = true;
      render();
      return;
    }
    if (drag && drag.type === "move") {
      var g = grid();
      drag.delta = [Math.round((w[0] - drag.start[0]) / g) * g,
                    Math.round((w[1] - drag.start[1]) / g) * g];
      if (drag.delta[0] || drag.delta[1]) drag.moved = true;
      render();
      return;
    }
    if (drag && drag.type === "pan") {
      view.ox = drag.ox + (e.clientX - drag.sx);
      view.oy = drag.oy + (e.clientY - drag.sy);
      if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 3) {
        drag.moved = true;
      }
      render();
      return;
    }
    if (mode === "route" && route.length) {
      drag = { type: "preview", ghost: snap(constrain45(route[route.length - 1], w)) };
      render();
      drag = null;
    }
  }

  function onMouseUp() {
    if (!drag) return;
    var d = drag;
    drag = null;
    if (d.type === "end" && d.moved && d.ghost) {
      send("move-track-endpoint",
           { segment: d.uuid, end: d.which, to: d.ghost });
      return;
    }
    if (d.type === "move" && d.moved && d.ids.length) {
      send("move-items", { ids: d.ids, dx: d.delta[0], dy: d.delta[1] });
      return;
    }
    render();
  }

  function onDblClick() {
    if (mode === "route") finishRoute();
  }

  function onWheel(e) {
    if (!cur()) return;
    e.preventDefault();
    var r = canvas.getBoundingClientRect();
    var px = e.clientX - r.left, py = e.clientY - r.top;
    var before = toWorld(px, py);
    var f = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    view.s = Math.max(0.2, Math.min(view.s * f, 200));
    view.ox = px - before[0] * view.s;
    view.oy = py - before[1] * view.s;
    render();
    $("#sb-zoom").textContent = (view.s / 6).toFixed(1) + "×";
  }

  function pushWaypoint(w) {
    var p = route.length ?
      snap(constrain45(route[route.length - 1], w)) : snap(w);
    if (!route.length || !samePt(route[route.length - 1], p)) route.push(p);
    render();
  }

  function finishRoute() {
    var pts = [], i;
    for (i = 0; i < route.length; i++) {
      if (!i || !samePt(pts[pts.length - 1], route[i])) pts.push(route[i]);
    }
    route = [];
    if (pts.length < 2) { render(); return; }
    send(kind() === "pcb" ? "add-track" : "add-wire", { points: pts });
  }

  function cancelRoute() {
    route = [];
    render();
  }

  // ---- server round-trips ----------------------------------------------- //

  function send(op, args) {
    var c = cur();
    if (!c) return;
    return fetch(EDIT_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: kind(), file: c.file, op: op, args: args || {} })
    }).then(function (res) {
      return res.json().then(function (out) {
        if (!res.ok || !out.ok) {
          throw new Error((out && out.reason) || ("http " + res.status));
        }
        return out;
      });
    }).then(function (out) {
      var note = { undo: "undone", redo: "redone", "move-items": "moved",
                   "delete-items": "deleted", "add-track": "track added",
                   "add-via": "via placed", "add-wire": "wire drawn",
                   "add-label": "label placed", "add-power": "power placed",
                   "rotate-items": "rotated", "move-track-endpoint": "endpoint moved" };
      flash((note[op] || op) + (op === "undo" && !out.result.undone ? " — nothing to undo" :
             op === "redo" && !out.result.redone ? " — nothing to redo" : ""));
      return reload();
    }).catch(function (err) {
      flash("edit failed: " + err.message);
      return reload();
    });
  }

  function reload() {
    var k = kind(), c = data[k];
    var url = ITEMS_URL + "?kind=" + k + (c ? "&file=" + encodeURIComponent(c.file) : "");
    return fetch(url, { cache: "no-store" }).then(function (res) {
      if (!res.ok) throw new Error("http " + res.status);
      return res.json();
    }).then(function (out) {
      if (!out.ok) throw new Error(out.reason || "no model");
      data[k] = out;
      var known = {};
      var it = out.items;
      ["segments", "vias", "wires", "symbols", "labels"].forEach(function (key) {
        (it[key] || []).forEach(function (x) { known[x.uuid] = true; });
      });
      sel = sel.filter(function (u) { return known[u]; });
      if (!view.fitted[k]) { view.fitted[k] = true; fit(); }
      $("#canvas-note").hidden = true;
      render();
      updateHint();
    }).catch(function () {
      render();
    });
  }

  // ---- chrome (toolbar, hint, keys) ------------------------------------- //

  function updateHint() {
    var el = $("#ed-hint");
    if (!el) return;
    var c = cur();
    var base = (c ? c.file : "no design file") + " · grid " + grid() + " mm · ";
    var texts = {
      select: "drag: move · shift-click: multi-select · ⌫: delete · ⌘Z: undo",
      route: "click: waypoints · ⏎/double-click: finish · esc: cancel · ⌫: last point",
      via: "click: place via",
      label: "click: place label",
      power: "click: place power symbol"
    };
    el.textContent = base + (texts[mode] || texts.select);
  }

  function setMode(m) {
    mode = m;
    if (m !== "route") route = [];
    Array.prototype.forEach.call($("#ed-bar").querySelectorAll("[data-mode]"),
      function (btn) {
        btn.classList.toggle("sel", btn.dataset.mode === m);
      });
    var text = $("#ed-text");
    text.hidden = (m !== "label" && m !== "power");
    if (m === "label") { text.placeholder = "label text"; text.value = text.value || "NET"; }
    if (m === "power") { text.placeholder = "power name"; text.value = text.value || "GND"; }
    updateHint();
    render();
  }

  function esc() {
    if (route.length) { cancelRoute(); return true; }
    if (mode !== "select") { setMode("select"); return true; }
    return false;
  }

  function onKey(e) {
    var t = e.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) return;
    if (pal.open) return;
    var k = e.key;
    if ((e.metaKey || e.ctrlKey) && (k === "z" || k === "Z" || k === "y" || k === "Y")) {
      e.preventDefault();
      send((k === "y" || k === "Y" || e.shiftKey) ? "redo" : "undo", {});
      return;
    }
    if (k === "Delete" || k === "Backspace") {
      if (route.length && k === "Backspace") {
        e.preventDefault();
        route.pop();
        render();
        return;
      }
      if (sel.length) {
        e.preventDefault();
        send("delete-items", { ids: sel.slice() });
        sel = [];
      }
      return;
    }
    if (k === "Enter" && route.length) {
      e.preventDefault();
      finishRoute();
      return;
    }
    if (k === "Escape") { esc(); return; }
    if ((k === "r" || k === "R") && kind() === "sch") {
      var ids = sel.filter(draggable);
      if (ids.length) {
        e.preventDefault();
        send("rotate-items", { ids: ids, angle: e.shiftKey ? -90 : 90 });
      }
    }
  }

  function onView(v) {
    var live = (v === "pcb" || v === "sch");
    $("#ed-bar").hidden = !live;
    $("#ed-bar").className = "ed-bar kind-" + (v === "pcb" ? "pcb" : "sch");
    $("#ed-hint").hidden = !live;
    $("#board").hidden = !live;
    $("#canvas-note").hidden = live && !!cur();
    if (!live) { render(); return; }
    $("#ed-route").textContent = v === "pcb" ? "Track" : "Wire";
    setMode("select");
    if (!data[kind()]) reload();
    else { render(); updateHint(); }
  }

  function init() {
    canvas = $("#board");
    ctx = canvas.getContext("2d");
    dpr = window.devicePixelRatio || 1;
    canvas.addEventListener("mousedown", onMouseDown);
    canvas.addEventListener("mousemove", onMouseMove);
    canvas.addEventListener("dblclick", onDblClick);
    canvas.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("mouseup", onMouseUp);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", function () { render(); });
    Array.prototype.forEach.call($("#ed-bar").querySelectorAll("[data-mode]"),
      function (btn) {
        btn.addEventListener("click", function () { setMode(btn.dataset.mode); });
      });
  }

  function selection() { return sel.slice(); }
  return { init: init, onView: onView, esc: esc, selection: selection, reload: reload };
}());
// ---- chat + agent ghosts (M4) -------------------------------------------

var Chat = (function () {
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function ghostCard(g) {
    var ghost = g.ghost || {};
    var n = (ghost.added || []).length + "/" +
            (ghost.changed || []).length + "/" +
            (ghost.removed || []).length;
    return '<div class="ghost ' + esc(g.class) + '" data-id="' + esc(g.id) + '">' +
      '<div class="gh-head mono"><b>' + esc(g.op) + "</b> " + esc(g.kind) +
        " · " + esc(g.file) + "</div>" +
      '<div class="gh-reason mono">' + esc(g.class) + " — " + esc(g.reason) + "</div>" +
      '<div class="gh-ghost mono">add/chg/del ' + n + "</div>" +
      '<div class="gh-acts"><button data-act="apply">Apply</button>' +
      '<button data-act="dismiss">Dismiss</button></div></div>';
  }

  function renderGhosts(ghosts) {
    var box = $("#chat-ghosts");
    box.innerHTML = (ghosts || []).map(ghostCard).join("") ||
      '<div class="gh-empty mono">no pending agent edits</div>';
    Array.prototype.forEach.call(box.querySelectorAll("button[data-act]"),
      function (btn) {
        btn.addEventListener("click", function () {
          var card = btn.closest ? btn.closest(".ghost") : btn.parentNode.parentNode;
          act(card.getAttribute("data-id"), btn.dataset.act);
        });
      });
  }

  function refreshGhosts() {
    fetch("/agent-ghosts", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (out) { if (out.ok) renderGhosts(out.ghosts || []); })
      .catch(function () {});
  }

  function renderLog(st) {
    var box = $("#chat-log");
    var rows = (st && st.chat && st.chat.tail) || [];
    box.innerHTML = rows.map(function (r) {
      var who = r.role === "user" ? "user" : "agent";
      var items = (r.items && r.items.length)
        ? '<span class="ci mono">[' + esc(r.items.join(" ")) + "]</span> " : "";
      return '<div class="cline ' + who + '"><span class="cwho mono">' + who +
        "</span> " + items + esc(r.text) + "</div>";
    }).join("");
    box.scrollTop = box.scrollHeight;
  }

  function render(st) {
    renderLog(st);
    refreshGhosts();
  }

  function act(id, action) {
    fetch("/agent-ghost", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: id, action: action })
    }).then(function (r) { return r.json(); })
      .then(function () {
        refreshGhosts();
        if (action === "apply") Ed.reload();
      })
      .catch(function () {});
  }

  function send() {
    var input = $("#chat-text");
    var text = (input.value || "").trim();
    if (!text) return;
    var hex = "0123456789abcdef", id = "";
    for (var i = 0; i < 8; i++) id += hex[Math.floor(Math.random() * 16)];
    fetch("/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: text, id: id, channel: "main",
        items: Ed.selection(), agent: true,
        apply_mode: $("#chat-apply").value
      })
    }).then(function (r) { return r.json(); })
      .then(function () { input.value = ""; refreshGhosts(); })
      .catch(function () {});
  }

  function init() {
    var apply = $("#chat-apply");
    try { apply.value = localStorage.getItem("netloom.v5.apply-mode") || "review"; } catch (e) {}
    if (!apply.value) apply.value = "review";
    apply.addEventListener("change", function () {
      try { localStorage.setItem("netloom.v5.apply-mode", apply.value); } catch (e) {}
    });
    $("#chat-send").addEventListener("submit", function (e) {
      e.preventDefault();
      send();
    });
    refreshGhosts();
  }

  return { render: render, init: init, send: send };
}());

// ---- project files tree (M5) from GET /files.json ------------------------

var Files = (function () {
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function fmtSize(n) {
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
    if (n >= 1024) return Math.round(n / 1024) + " kB";
    return n + " B";
  }

  function tree(files) {
    var root = { dirs: {}, files: [] };
    (files || []).forEach(function (f) {
      var parts = String(f.path).split("/");
      var node = root;
      for (var i = 0; i < parts.length - 1; i++) {
        node.dirs[parts[i]] = node.dirs[parts[i]] || { dirs: {}, files: [] };
        node = node.dirs[parts[i]];
      }
      var last = parts[parts.length - 1];
      if (f.dir) {
        node.dirs[last] = node.dirs[last] || { dirs: {}, files: [] };
      } else {
        node.files.push({ name: last, size: f.size });
      }
    });
    return root;
  }

  function renderNode(node) {
    var html = Object.keys(node.dirs).sort().map(function (name) {
      return "<li><details open><summary class=\"f-dir\">" + esc(name) +
        "</summary>" + renderNode(node.dirs[name]) + "</details></li>";
    }).join("");
    html += node.files.map(function (f) {
      return '<li class="f-file"><span class="f-name">' + esc(f.name) +
        '</span><span class="f-size mono">' + fmtSize(f.size) + "</span></li>";
    }).join("");
    return "<ul>" + html + "</ul>";
  }

  function load() {
    return fetch("/files.json", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (out) {
        var box = $("#file-tree");
        if (!out.ok || !out.files || !out.files.length) {
          box.innerHTML = '<div class="empty mono">no project files</div>';
          return;
        }
        box.innerHTML = renderNode(tree(out.files));
      })
      .catch(function () {
        $("#file-tree").innerHTML = '<div class="empty mono">files unavailable</div>';
      });
  }

  return { load: load };
}());

// ---- bottom sheet panes (M5): RUNS + BOM from status.json ----------------

var Sheet = (function () {
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function runs(st) {
    var box = $("#runs-list");
    var rows = st.runs || [];
    if (!rows.length) {
      box.innerHTML = '<div class="empty mono">no tool runs yet</div>';
      return;
    }
    box.innerHTML = rows.map(function (r) {
      var cls = "run" + (r.running ? " running"
        : (r.exit === 0 ? " ok" : (r.exit == null ? "" : " bad")));
      var rc = r.running ? "…" : (r.exit == null ? "—" : r.exit);
      return '<div class="' + cls + '">' +
        '<span class="ts mono">' + esc(r.ts) + "</span>" +
        '<span class="label">' + esc(r.label || r.tool) + "</span>" +
        '<span class="detail mono">' + esc(r.detail) + "</span>" +
        '<span class="dur mono">' +
        (r.duration_s != null ? esc(r.duration_s) + "s" : "") + "</span>" +
        '<span class="rc mono">' + esc(rc) + "</span></div>";
    }).join("");
  }

  function bom(st) {
    var head = $("#bom-head"), box = $("#bom-body"), b = st.bom;
    if (!b || !b.count) {
      head.textContent = "";
      box.innerHTML = '<div class="empty mono">no BOM yet — it builds when ' +
        "the schematic renders</div>";
      return;
    }
    head.innerHTML = esc(b.count) + " parts · " + esc((b.groups || []).length) +
      " groups · updated " + esc(b.updated) +
      ' · <a href="' + esc(b.csv_url) + '" target="_blank">bom.csv</a>';
    box.innerHTML = '<table class="bom-table"><thead><tr>' +
      "<th>qty</th><th>refs</th><th>value</th><th>footprint</th></tr></thead><tbody>" +
      (b.groups || []).map(function (g) {
        return '<tr><td class="mono">' + esc(g.qty) + "</td>" +
          '<td class="mono">' + esc(g.refs) + "</td>" +
          "<td>" + esc(g.value) + "</td>" +
          '<td class="mono">' + esc(g.footprint) + "</td></tr>";
      }).join("") + "</tbody></table>";
  }

  function render(st) {
    runs(st);
    bom(st);
  }

  return { render: render };
}());

// ---- guided wizards (M5): order boards, run simulation, find parts -------
// Modal steppers over the existing endpoints/CLIs only: POST /run (kicad_drc,
// kicad_fab, kicad_netlist -> sim deck, spice_run --want-raw), GET /parts and
// POST /part (part_fetch). #wizard=<id>&auto=1 drives one to completion
// headlessly (no clicks) for the smoke harness.

var Wizards = (function () {
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function post(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().then(function (out) { out._http = r.status; return out; });
    });
  }

  function get(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) { return r.json(); });
  }

  function status() { return get(STATUS_URL); }

  function wait(ms) {
    return new Promise(function (res) { setTimeout(res, ms); });
  }

  function seenRuns(st, tool) {
    var seen = {};
    (st.runs || []).forEach(function (r) {
      if (r.tool === tool && r.ts) seen[r.ts] = true;
    });
    return seen;
  }

  function waitRun(tool, seen, timeoutMs) {
    var t0 = Date.now();
    function tick() {
      return status().then(function (st) {
        var rows = st.runs || [], row = null;
        for (var i = 0; i < rows.length; i++) {
          if (rows[i].tool !== tool) continue;
          if (rows[i].running || (rows[i].ts && !seen[rows[i].ts])) {
            row = rows[i];
            break;
          }
        }
        if (row && !row.running && row.exit != null) return { st: st, row: row };
        if (Date.now() - t0 > (timeoutMs || 180000)) throw new Error(tool + " timed out");
        return wait(1000).then(tick);
      });
    }
    return tick();
  }

  function m(row) { return (row && row.metrics) || {}; }

  function okExit(row, allow5) {
    return !!row && (row.exit === 0 || (allow5 && row.exit === 5));
  }

  var wz = null;

  function body(html) { $("#wz-body").innerHTML = html; }

  function paint() {
    var def = DEFS[wz.id];
    $("#wz-steps").innerHTML = def.steps.map(function (s, i) {
      return '<li class="' + (i < wz.step ? "done" : (i === wz.step ? "on" : "")) +
        '">' + esc(s.title) + "</li>";
    }).join("");
    $("#wz-next").textContent = (wz.done || wz.step >= def.steps.length - 1)
      ? "Close" : "Next";
  }

  function enter() {
    var def = DEFS[wz.id], mine = wz;
    paint();
    def.steps[wz.step].run(wz).then(function (html) {
      if (wz !== mine) return;
      if (html != null) body(html);
      if (wz.step >= def.steps.length - 1) {
        wz.done = true;
        $("#wizard").setAttribute("data-done", "1");
        paint();
      } else if (wz.auto) {
        wait(300).then(function () { if (wz === mine) next(); });
      }
    }).catch(function (err) {
      if (wz !== mine) return;
      $("#wizard").setAttribute("data-done", "error");
      body('<div class="wz-err mono">failed: ' + esc(err.message || err) + "</div>");
    });
  }

  function next() {
    if (!wz) return;
    if (wz.done) return close();
    var def = DEFS[wz.id];
    if (def.guard && !def.guard(wz)) { flash(def.guardMsg); return; }
    if (wz.step >= def.steps.length - 1) return close();
    wz.step += 1;
    enter();
  }

  function close() {
    $("#wizard").hidden = true;
    wz = null;
  }

  function open(id, opts) {
    var def = DEFS[id];
    if (!def) return false;
    wz = { id: id, step: 0, auto: !!(opts && opts.auto), data: {}, done: false };
    $("#wz-title").textContent = def.title;
    $("#wizard").hidden = false;
    $("#wizard").setAttribute("data-wizard", id);
    $("#wizard").setAttribute("data-done", "0");
    enter();
    return true;
  }

  function decksOf(out) {
    return (out.files || []).filter(function (f) {
      return !f.dir && /\.cir$/.test(f.path);
    }).map(function (f) { return f.path; });
  }

  function createDeck(w) {
    return status().then(function (st) {
      w.seen = seenRuns(st, "kicad_netlist.py");
      return post("/run", { tool: "sim-deck" });
    }).then(function (out) {
      if (!out.ok) throw new Error(out.reason || "sim-deck refused");
      return waitRun("kicad_netlist.py", w.seen, 120000);
    }).then(function (r) {
      if (!okExit(r.row)) throw new Error("sim-deck failed: " + r.row.detail);
      return get("/files.json");
    }).then(function (out) {
      w.data.decks = decksOf(out);
      if (w.data.decks.length) {
        w.data.deck = w.data.decks[w.data.decks.length - 1];
      }
    });
  }

  function deckPicker(w) {
    var list = (w.data.decks || []).map(function (d) {
      return '<label><input type="radio" name="wz-deck" data-pick="deck" value="' +
        esc(d) + '"' + (d === w.data.deck ? " checked" : "") + "> " +
        '<span class="mono">' + esc(d) + "</span></label>";
    }).join("");
    return '<div class="wz-pick">' +
      (list || '<div class="wz-note mono">no sim deck in the project</div>') +
      '</div><button data-act="makedeck">Create deck from schematic</button>';
  }

  function partsSearch(w) {
    w.data.q = w.data.q || "NE555";
    return get("/parts?q=" + encodeURIComponent(w.data.q)).then(function (out) {
      if (!out.ok) throw new Error(out.reason || "search unavailable");
      w.data.results = out.results || [];
      if (!w.data.results.length) throw new Error("no results for " + w.data.q);
      if (!w.data.lcsc) w.data.lcsc = w.data.results[0].lcsc;
      return partsPicker(w);
    });
  }

  function partsPicker(w) {
    var rows = (w.data.results || []).map(function (p) {
      return '<label><input type="radio" name="wz-lcsc" data-pick="lcsc" value="' +
        esc(p.lcsc) + '"' + (p.lcsc === w.data.lcsc ? " checked" : "") + "> " +
        '<span class="mono">' + esc(p.lcsc) + "</span> " + esc(p.mpn) +
        ' <span class="wz-dim">' +
        esc(String(p.desc || "").slice(0, 60)) + "</span></label>";
    }).join("");
    return '<div class="wz-search"><input id="wz-q" class="mono" type="text" value="' +
      esc(w.data.q) + '"><button data-act="search">Search</button></div>' +
      '<div class="wz-pick">' + rows + "</div>";
  }

  var DEFS = {
    order: {
      title: "Order boards",
      steps: [
        { title: "Check DRC", run: function (w) {
            return status().then(function (st) {
              w.seen = seenRuns(st, "kicad_drc.py");
              return post("/run", { tool: "drc" });
            }).then(function (out) {
              if (!out.ok) throw new Error(out.reason || "drc refused");
              body('<div class="wz-note mono">running DRC…</div>');
              return waitRun("kicad_drc.py", w.seen, 180000);
            }).then(function (r) {
              if (!okExit(r.row, true)) {
                throw new Error("drc failed: " + r.row.detail);
              }
              w.drcErrors = m(r.row).errors || 0;
              return '<div class="wz-row"><b>DRC</b> <span class="mono">' +
                esc(r.row.detail) + "</span></div>" +
                (w.drcErrors ? '<div class="wz-warn mono">DRC gate: fab export ' +
                  "is blocked while errors are open.</div>" : "");
            });
          } },
        { title: "Export fab", run: function (w) {
            return get("/freshness").then(function (fr) {
              w.fabStale = (fr.artifacts || []).some(function (a) {
                return a.name === "fab" && a.stale;
              });
              return status();
            }).then(function (st) {
              w.seen = seenRuns(st, "kicad_fab.py");
              return post("/run", { tool: "fab" });
            }).then(function (out) {
              if (!out.ok) throw new Error(out._http === 409
                ? "fab blocked by the DRC gate (" + out.errors + " open errors)"
                : (out.reason || "fab refused"));
              w.fabWarning = out.warning || null;
              body('<div class="wz-note mono">exporting fab…</div>' +
                (w.fabWarning ? '<div class="wz-warn mono">' + esc(w.fabWarning) +
                  "</div>" : ""));
              return waitRun("kicad_fab.py", w.seen, 300000);
            }).then(function (r) {
              if (!okExit(r.row)) {
                throw new Error("fab export failed: " + r.row.detail);
              }
              return '<div class="wz-row"><b>fab export</b> <span class="mono">' +
                esc(r.row.detail) + "</span></div>" +
                (w.fabWarning ? '<div class="wz-warn mono">' +
                  esc(w.fabWarning) + "</div>" : "");
            });
          } },
        { title: "Order", run: function () {
            return status().then(function (st) {
              var zip = null;
              ((st.export && st.export.groups) || []).forEach(function (g) {
                (g.items || []).forEach(function (it) {
                  if (/\.zip$/.test(it.file || "") &&
                      /gerber/i.test(g.label + it.file)) zip = it.file;
                });
              });
              if (!zip) throw new Error("gerber zip not found after fab export");
              return '<div class="wz-row"><b>gerber zip</b> ' +
                (zip ? '<a href="/export?file=' + esc(zip) + '">' + esc(zip) + "</a>"
                     : '<span class="mono">not found — export fab first</span>') +
                "</div>" +
                '<div class="wz-note">Next step: upload the zip at jlcpcb.com — ' +
                "quote, DFM check and SMT assembly options appear right after " +
                "upload.</div>";
            });
          } }
      ]
    },
    sim: {
      title: "Run simulation",
      guard: function (w) { return !!w.data.deck; },
      guardMsg: "pick or create a sim deck first",
      steps: [
        { title: "Pick / create deck", run: function (w) {
            return get("/files.json").then(function (out) {
              w.data.decks = decksOf(out);
              if (!w.data.decks.length && w.auto) return createDeck(w);
              if (!w.data.deck && w.data.decks.length) {
                w.data.deck = w.data.decks[w.data.decks.length - 1];
              }
            }).then(function () {
              return deckPicker(w);
            });
          } },
        { title: "Run spice_run", run: function (w) {
            return status().then(function (st) {
              w.seen = seenRuns(st, "spice_run.py");
              return post("/run", { tool: "sim", deck: w.data.deck });
            }).then(function (out) {
              if (!out.ok) throw new Error(out.reason || "sim refused");
              body('<div class="wz-note mono">running spice_run --want-raw…</div>');
              return waitRun("spice_run.py", w.seen, 180000);
            }).then(function (r) {
              if (!okExit(r.row)) {
                throw new Error("spice_run failed: " + r.row.detail);
              }
              w.simRow = r.row;
              return '<div class="wz-row"><b>spice_run</b> <span class="mono">' +
                esc(r.row.detail) + "</span></div>";
            });
          } },
        { title: "SIM output", run: function (w) {
            return get("/doc/sim.json").catch(function () { return {}; })
              .then(function (rep) {
                return status().then(function (st) {
                  var sim = st.sim || {};
                  var measures = (rep && rep.measures) || sim.measures || {};
                  var rows = Object.keys(measures).map(function (k) {
                    return '<tr><td class="mono">' + esc(k) +
                      '</td><td class="mono">' + esc(measures[k]) + "</td></tr>";
                  }).join("");
                  var files = (rep && (rep.raw_path || rep.log_path))
                    ? '<div class="wz-note mono">raw: ' + esc(rep.raw_path || "—") +
                      "<br>log: " + esc(rep.log_path || "—") + "</div>"
                    : '<div class="wz-note mono">' + (sim.analyses || []).length +
                      " analysis run(s) · raw + log under sim/</div>";
                  var errs = ((rep && rep.errors) || []).map(function (e) {
                    return esc(typeof e === "string" ? e : JSON.stringify(e));
                  }).join("<br>");
                  return '<div class="wz-row"><b>deck</b> <span class="mono">' +
                    esc(w.data.deck) + "</span></div>" +
                    (rows ? '<table class="wz-table"><tbody>' + rows + "</tbody></table>"
                          : '<div class="wz-note mono">no measures in the output ' +
                            "(--want-raw keeps the raw; .meas needs batch mode)</div>") +
                    files +
                    (errs ? '<div class="wz-warn mono">' + errs + "</div>" : "");
                });
              });
          } }
      ]
    },
    parts: {
      title: "Find parts",
      guard: function (w) { return !!w.data.lcsc; },
      guardMsg: "search and pick a part first",
      steps: [
        { title: "Search LCSC", run: function (w) {
            return partsSearch(w);
          } },
        { title: "Import (part_fetch)", run: function (w) {
            return status().then(function (st) {
              w.seen = seenRuns(st, "part_fetch.py");
              return post("/part", { lcsc_id: w.data.lcsc });
            }).then(function (out) {
              if (!out.ok) throw new Error(out.reason || "import refused");
              body('<div class="wz-note mono">importing ' + esc(w.data.lcsc) + "…</div>");
              return waitRun("part_fetch.py", w.seen, 180000);
            }).then(function (r) {
              if (!okExit(r.row)) {
                throw new Error("import failed: " + r.row.detail);
              }
              w.importRow = r.row;
              return '<div class="wz-row"><b>import</b> <span class="mono">' +
                esc(r.row.detail) + "</span></div>";
            });
          } },
        { title: "Confirm", run: function (w) {
            var picked = (w.data.results || []).filter(function (p) {
              return p.lcsc === w.data.lcsc;
            })[0] || {};
            return Promise.resolve(
              '<div class="wz-row"><b>' + esc(picked.mpn || w.data.lcsc) + "</b> " +
              esc(picked.manufacturer || "") + "</div>" +
              '<div class="wz-note mono">' + esc(picked.desc || "") + "</div>" +
              '<div class="wz-row">imported — <span class="mono">' +
              esc((w.importRow && w.importRow.detail) || "") + "</span></div>" +
              '<div class="wz-note">Next step: place the symbol in the schematic ' +
              "view, or ask the agent to add it to the design.</div>");
          } }
      ]
    }
  };

  $("#wz-body").addEventListener("click", function (e) {
    var t = e.target;
    if (!wz || !t || !t.getAttribute) return;
    var act = t.getAttribute("data-act");
    if (act === "makedeck") {
      t.setAttribute("disabled", "disabled");
      createDeck(wz).then(function () { body(deckPicker(wz)); })
        .catch(function (err) {
          body('<div class="wz-err mono">failed: ' + esc(err.message || err) + "</div>");
        });
    } else if (act === "search") {
      var q = $("#wz-q");
      wz.data.q = (q && q.value) || wz.data.q;
      wz.data.lcsc = null;
      partsSearch(wz).then(function (html) { body(html); })
        .catch(function (err) {
          body('<div class="wz-err mono">failed: ' + esc(err.message || err) + "</div>");
        });
    }
  });

  $("#wz-body").addEventListener("change", function (e) {
    var t = e.target;
    if (!wz || !t || !t.getAttribute) return;
    var pick = t.getAttribute("data-pick");
    if (pick === "deck") wz.data.deck = t.value;
    if (pick === "lcsc") wz.data.lcsc = t.value;
  });

  registerCommand("wizard.order", "Order boards", "wizard: DRC → fab → order",
    function () { open("order"); });
  registerCommand("wizard.sim", "Run simulation", "wizard: deck → spice_run → output",
    function () { open("sim"); });
  registerCommand("wizard.parts", "Find parts", "wizard: search → import → confirm",
    function () { open("parts"); });

  return { open: open, close: close, next: next };
}());

// ---- wiring -------------------------------------------------------------

function init() {
  $("#sb-zoom").textContent = state.zoom.toFixed(1) + "×";

  $("#toggle-left").addEventListener("click", function () { toggleDrawer("left"); });
  $("#toggle-right").addEventListener("click", function () { toggleDrawer("right"); });
  $("#toggle-sheet").addEventListener("click", function () { toggleSheet(); });
  $("#toggle-palette").addEventListener("click", palToggle);
  $("#pal-backdrop").addEventListener("click", palClose);
  $("#pal-input").addEventListener("input", palRender);

  Array.prototype.forEach.call($("#view-switch").children, function (btn) {
    btn.addEventListener("click", function () { setView(btn.dataset.view); });
  });
  Array.prototype.forEach.call(document.querySelectorAll("[data-close]"), function (btn) {
    btn.addEventListener("click", function () {
      if (btn.dataset.close === "sheet") toggleSheet(false);
      else toggleDrawer(btn.dataset.close, false);
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll(".sheet-tabs [data-tab]"), function (btn) {
    btn.addEventListener("click", function () {
      var tab = btn.dataset.tab;
      Array.prototype.forEach.call(document.querySelectorAll(".sheet-tabs [data-tab]"), function (b) {
        b.classList.toggle("sel", b === btn);
      });
      Array.prototype.forEach.call(document.querySelectorAll(".pane-body[data-tab]"), function (p) {
        p.hidden = p.dataset.tab !== tab;
      });
    });
  });

  window.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      palToggle();
      return;
    }
    if (pal.open) {
      if (e.key === "Escape") { e.preventDefault(); palClose(); }
      else if (e.key === "ArrowDown") {
        e.preventDefault();
        pal.sel = (pal.sel + 1) % Math.max(pal.items.length, 1);
        palRender();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        pal.sel = (pal.sel + pal.items.length - 1) % Math.max(pal.items.length, 1);
        palRender();
      } else if (e.key === "Enter") {
        e.preventDefault();
        palRun(pal.sel);
      }
      return;
    }
    if (e.key === "Escape" && !Ed.esc()) closePanels();
  });

  Ed.init();
  Chat.init();
  $("#wz-next").addEventListener("click", function () { Wizards.next(); });
  $("#wz-close").addEventListener("click", function () { Wizards.close(); });
  $("#wz-backdrop").addEventListener("click", function () { Wizards.close(); });
  var wzHash = /wizard=([a-z-]+)/.exec(location.hash);
  if (wzHash) Wizards.open(wzHash[1], { auto: /auto=1/.test(location.hash) });
  Files.load();
  var hashView = location.hash.replace("#", "");
  if (VIEW_SUB[hashView] && hashView !== state.view) setView(hashView);
  else Ed.onView(state.view);
  poll();
  setInterval(poll, POLL_MS);
}

init();
