// Canvas core, taken unchanged from analysis-graph 0.3.17 (src/analysis_graph/static/widget.js,
// https://github.com/prestonsw/analysis-graph, MIT, Copyright (c) 2026 Preston): the element
// helpers and the wire router that runs wires through the gaps between cards. Only this
// comment and the export line at the end are new, so fixes can be copied across.

const GRID = 20; // minor grid spacing in world units; nodes snap to it
const MAJOR = 5; // a major line every 5 minor lines

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const svgNS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

const snap = (v) => Math.round(v / GRID) * GRID;

// ------------------------------------------------------------ wire routing
// Wires run along the graph paper: horizontal and vertical legs with rounded corners, through
// the gaps between cards, never behind one. Each wire is a shortest path with few bends on a
// grid made from the cards' edges and the middles of the gaps between them. Wires from the same
// output share their trunk; wires from different outputs that would share a gap are then
// spread into lanes side by side, ordered so they cross as little as possible.
const WIRE_CLEAR = 14; // how far a wire stays from a card
const WIRE_STUB = 22; // straight run out of an output and into an input
const WIRE_BEND = 36; // a bend costs as much as this much extra length
const WIRE_LANE = 12; // space between wires side by side in a gap (less where the gap is narrow)
const WIRE_RADIUS = 60; // corners are rounded as wide as the legs allow, up to this

// rects: [{x, y, w, h}] card boxes. wires: [{id, key, a: {x, y}, b: {x, y}}], a the output
// handle and b the input handle; wires with the same key (same output) may share legs.
// Returns Map id -> list of points, or no entry when a wire can't be routed.
// keep: Map id -> points from an earlier call, reused as they are for those wires (while a card
// is dragged, only the wires it touches are routed again). out.raw holds the points before the
// lanes were spread, to pass back as keep.
function routeWires(rects, wires, keep = null) {
  const C = WIRE_CLEAR;
  // hard: the cards themselves, which wires never cross. soft: a band around each card that
  // wires avoid when there is room, so they can still squeeze between cards placed close.
  const hard = rects.map((r) => ({ x0: r.x - 2, y0: r.y - 2, x1: r.x + r.w + 2, y1: r.y + r.h + 2 }));
  const soft = rects.map((r) => ({ x0: r.x - C, y0: r.y - C, x1: r.x + r.w + C, y1: r.y + r.h + C }));
  const inside = (x, y) => hard.some((b) => x > b.x0 && x < b.x1 && y > b.y0 && y < b.y1);
  // The straight run out of a handle stops halfway to a card in the way.
  const room = (x, y, dir) => {
    let d = WIRE_STUB * 2;
    for (const b of hard) if (y > b.y0 && y < b.y1) d = Math.min(d, dir > 0 ? (b.x0 >= x ? b.x0 - x : d) : (b.x1 <= x ? x - b.x1 : d));
    return Math.max(2, Math.min(WIRE_STUB, d / 2));
  };
  const ends = wires.map((w) => ({ w, s: { x: Math.round(w.a.x + room(w.a.x, w.a.y, 1)), y: w.a.y }, t: { x: Math.round(w.b.x - room(w.b.x, w.b.y, -1)), y: w.b.y } }))
    .filter((e) => !inside(e.s.x, e.s.y) && !inside(e.t.x, e.t.y));
  const out = new Map();
  out.raw = new Map();
  const kept = new Map();
  for (const e of ends) if (keep?.has(e.w.id)) kept.set(e.w.id, keep.get(e.w.id));
  const todo = ends.filter((e) => !kept.has(e.w.id));
  if (!todo.length) { finish(); return out; }
  function finish() {
    for (const [id, pts] of kept) out.set(id, pts);
    for (const [id, pts] of out) out.raw.set(id, pts.map((p) => ({ ...p })));
    spreadLanes(out, rects, new Map(ends.map((e) => [e.w.id, e.w.key])));
  }

  // Grid lines: card edges, the edges of the bands around them, the middle of each gap between
  // cards, the wire ends, and a margin all round so a wire can always go around everything.
  const lines = (lo, hi, extra) => {
    const edges = [...new Set(hard.flatMap((b) => [lo(b), hi(b)]).map(Math.round))].sort((p, q) => p - q);
    const mids = [];
    for (let i = 1; i < edges.length; i++) if (edges[i] - edges[i - 1] > 6) mids.push(Math.round((edges[i] + edges[i - 1]) / 2));
    const v = [...edges, ...soft.flatMap((b) => [lo(b), hi(b)]).map(Math.round), ...mids, ...extra.map(Math.round)];
    const mn = Math.min(...v) - 2 * C, mx = Math.max(...v) + 2 * C;
    return { at: [...new Set([mn, mx, ...v])].sort((p, q) => p - q), mids: new Set(mids) };
  };
  // Lines in the middle of a gap read better than lines hugging a card, so runs along the
  // others cost a little more.
  const X = lines((b) => b.x0, (b) => b.x1, todo.flatMap((e) => [e.s.x, e.t.x]));
  const Y = lines((b) => b.y0, (b) => b.y1, todo.flatMap((e) => [e.s.y, e.t.y]));
  const xs = X.at, ys = Y.at, xMid = xs.map((v) => X.mids.has(v)), yMid = ys.map((v) => Y.mids.has(v));
  const NX = xs.length, NY = ys.length;
  const xi = new Map(xs.map((v, i) => [v, i])), yi = new Map(ys.map((v, i) => [v, i]));
  // pt[k]: grid point k is inside a box. hStep/vStep[k]: the step from k to the next point
  // right/down passes through a box.
  const lower = (arr, v) => { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] < v) lo = m + 1; else hi = m; } return lo; };
  function mark(boxes) {
    const pt = new Uint8Array(NX * NY), hStep = new Uint8Array(NX * NY), vStep = new Uint8Array(NX * NY);
    for (const b of boxes) {
      const i0 = Math.max(0, lower(xs, b.x0) - 1), i1 = lower(xs, b.x1), j0 = Math.max(0, lower(ys, b.y0) - 1), j1 = lower(ys, b.y1);
      for (let i = i0; i <= i1 && i < NX; i++) {
        for (let j = j0; j <= j1 && j < NY; j++) {
          const k = j * NX + i;
          const inX = xs[i] > b.x0 && xs[i] < b.x1, inY = ys[j] > b.y0 && ys[j] < b.y1;
          if (inX && inY) pt[k] = 1;
          if (inY && i + 1 < NX && (xs[i] + xs[i + 1]) / 2 > b.x0 && (xs[i] + xs[i + 1]) / 2 < b.x1) hStep[k] = 1;
          if (inX && j + 1 < NY && (ys[j] + ys[j + 1]) / 2 > b.y0 && (ys[j] + ys[j + 1]) / 2 < b.y1) vStep[k] = 1;
        }
      }
    }
    return { pt, hStep, vStep };
  }
  const H = mark(hard), S = mark(soft);

  // Legs already taken: step key -> set of wire keys, so other outputs' wires prefer free
  // gaps and a wire from the same output follows its siblings.
  const used = new Map();
  const DX = [1, 0, -1, 0], DY = [0, 1, 0, -1]; // east, south, west, north
  const N4 = NX * NY * 4;
  // Search state per (point, heading). seen[] holds the search number that last touched a
  // state, so nothing needs clearing between wires.
  const g = new Float64Array(N4), prev = new Int32Array(N4), seen = new Uint16Array(N4), done = new Uint16Array(N4);
  let search = 0;
  // A binary heap of states by f, ties going to the state nearer the end.
  let hf = new Float64Array(1024), hs = new Int32Array(1024), hn = 0;
  const push = (f, st) => {
    if (hn === hf.length) { const f2 = new Float64Array(hn * 2), s2 = new Int32Array(hn * 2); f2.set(hf); s2.set(hs); hf = f2; hs = s2; }
    let i = hn++;
    while (i > 0) { const p = (i - 1) >> 1; if (hf[p] <= f) break; hf[i] = hf[p]; hs[i] = hs[p]; i = p; }
    hf[i] = f; hs[i] = st;
  };
  const pop = () => {
    const top = hs[0], f = hf[--hn], st = hs[hn];
    let i = 0;
    for (;;) { const l = 2 * i + 1, r = l + 1; let m = -1, mf = f; if (l < hn && hf[l] < mf) { m = l; mf = hf[l]; } if (r < hn && hf[r] < mf) m = r; if (m < 0) break; hf[i] = hf[m]; hs[i] = hs[m]; i = m; }
    hf[i] = f; hs[i] = st;
    return top;
  };

  function astar(sk, tk, key) {
    if (++search === 65535) { search = 1; seen.fill(0); done.fill(0); }
    hn = 0;
    const tx = xs[tk % NX], ty = ys[(tk / NX) | 0];
    // slightly over-weighted distance to go: near-shortest paths, found much faster
    const h0 = (k) => 1.15 * (Math.abs(xs[k % NX] - tx) + Math.abs(ys[(k / NX) | 0] - ty));
    const s0 = sk * 4; // leaving the output heading east
    g[s0] = 0; prev[s0] = -1; seen[s0] = search; push(h0(sk), s0);
    while (hn) {
      const st = pop();
      if (done[st] === search) continue;
      done[st] = search;
      const k = st >> 2, d = st & 3;
      if (k === tk) return st;
      const x = k % NX, y = (k / NX) | 0;
      for (let nd = 0; nd < 4; nd++) {
        if (nd === (d + 2) % 4) continue; // no doubling back
        const nx = x + DX[nd], ny = y + DY[nd];
        if (nx < 0 || ny < 0 || nx >= NX || ny >= NY) continue;
        const nk = ny * NX + nx;
        if (H.pt[nk]) continue;
        const stepK = nd === 0 || nd === 1 ? k : nk; // the step's left/top point
        if ((nd & 1) ? H.vStep[stepK] : H.hStep[stepK]) continue;
        const len = Math.abs(xs[nx] - xs[x]) + Math.abs(ys[ny] - ys[y]);
        const who = used.get(stepK * 2 + (nd & 1));
        let cost = len * ((nd & 1) ? (xMid[x] ? 1 : 1.2) : (yMid[y] ? 1 : 1.2));
        // a gap already holding other outputs' wires costs more, so wires spread over the free
        // gaps; one holding only this output's wires costs less, so siblings follow one trunk
        let others = 0;
        if (who) for (const k2 of who) if (k2 !== key) others++;
        if ((nd & 1) ? S.vStep[stepK] : S.hStep[stepK]) cost *= 4 + 4 * others; // close along a card, worse when crowded
        else cost *= others ? 1 + 1.5 * others : who?.has(key) ? 0.4 : 1;
        const pin = pinned.get(nk);
        if (pin !== undefined && pin !== key && nk !== tk) cost += 400;
        if (nd !== d) cost += WIRE_BEND;
        if (nk === tk && nd !== 0) { if (nd === 2) continue; cost += WIRE_BEND; } // the last leg runs east, into the input
        const ns = nk * 4 + nd, ng = g[st] + cost;
        if (seen[ns] !== search || ng < g[ns]) { g[ns] = ng; prev[ns] = st; seen[ns] = search; push(ng + h0(nk), ns); }
      }
    }
    return -1;
  }

  // Siblings one after another, longest first, so the shared trunk is laid down once.
  // Where each wire leaves its output and enters its input: other wires keep off these points,
  // so they never run along a leg that is pinned level with a handle.
  const pinned = new Map();
  for (const e of ends) for (const pt of [e.s, e.t]) {
    const i = xi.get(Math.round(pt.x)), j = yi.get(Math.round(pt.y));
    if (i !== undefined && j !== undefined) pinned.set(j * NX + i, e.w.key);
  }
  todo.sort((p, q) => (p.w.key < q.w.key ? -1 : p.w.key > q.w.key ? 1 : (q.t.x - q.s.x) - (p.t.x - p.s.x)));
  for (const e of todo) {
    const sk = yi.get(Math.round(e.s.y)) * NX + xi.get(Math.round(e.s.x));
    const tk = yi.get(Math.round(e.t.y)) * NX + xi.get(Math.round(e.t.x));
    const end = astar(sk, tk, e.w.key);
    if (end < 0) continue;
    const ks = [];
    for (let st = end; st >= 0; st = prev[st]) {
      const k = st >> 2;
      if (ks[ks.length - 1] !== k) ks.push(k);
    }
    ks.reverse();
    for (let i = 1; i < ks.length; i++) {
      const p = ks[i - 1], q = ks[i], horiz = (p / NX | 0) === (q / NX | 0);
      const id = Math.min(p, q) * 2 + (horiz ? 0 : 1);
      if (!used.has(id)) used.set(id, new Set());
      used.get(id).add(e.w.key);
    }
    const pts = [{ x: e.w.a.x, y: e.w.a.y }, ...ks.map((k) => ({ x: xs[k % NX], y: ys[(k / NX) | 0] })), { x: e.w.b.x, y: e.w.b.y }];
    // Grid points are rounded: keep the end legs exactly level with the handles.
    pts[1].y = e.w.a.y; pts[pts.length - 2].y = e.w.b.y;
    out.set(e.w.id, simplify(pts));
  }
  finish();
  return out;
}

// Drop points in the middle of straight runs.
function simplify(pts) {
  const r = [pts[0]];
  for (let i = 1; i < pts.length; i++) {
    const p = pts[i], q = r[r.length - 1];
    if (Math.abs(p.x - q.x) < 0.5 && Math.abs(p.y - q.y) < 0.5) continue;
    if (r.length >= 2) {
      const o = r[r.length - 2];
      if ((Math.abs(o.x - q.x) < 0.5 && Math.abs(q.x - p.x) < 0.5) || (Math.abs(o.y - q.y) < 0.5 && Math.abs(q.y - p.y) < 0.5)) { r[r.length - 1] = p; continue; }
    }
    r.push(p);
  }
  return r;
}

// Wires that run along the same line over the same stretch are moved apart into lanes, one
// per output (wires from the same output stay together as one trunk until they branch off), so
// wires from different outputs never lie on top of each other. The lanes are ordered so the wires
// cross each other least where they turn off, and squeezed (never past the cards on either
// side) where the gap is narrow.
function spreadLanes(routes, rects, keyOf) {
  for (const vertical of [true, false]) {
    const along = vertical ? "y" : "x", across = vertical ? "x" : "y";
    const lo0 = vertical ? (r) => r.y : (r) => r.x, len0 = vertical ? (r) => r.h : (r) => r.w;
    const at0 = vertical ? (r) => r.x : (r) => r.y, size0 = vertical ? (r) => r.w : (r) => r.h;
    const segs = [];
    for (const [id, pts] of routes) {
      for (let i = 0; i < pts.length - 1; i++) {
        const p = pts[i], q = pts[i + 1];
        if (Math.abs(p[across] - q[across]) > 0.5) continue;
        // which side the legs before and after this one go to: -1 left/up, 1 right/down
        const sideIn = i > 0 ? Math.sign(pts[i - 1][across] - p[across]) : 0, sideOut = i < pts.length - 2 ? Math.sign(pts[i + 2][across] - q[across]) : 0;
        // the first and last legs are level with the handles: they stay, and others move aside
        segs.push({ id, key: keyOf.get(id), i, fixed: i === 0 || i === pts.length - 2, at: p[across], lo: Math.min(p[along], q[along]), hi: Math.max(p[along], q[along]),
          ends: [[p[along], sideIn], [q[along], sideOut]] });
      }
    }
    const byLine = new Map();
    for (const sg of segs) { const k = Math.round(sg.at); if (!byLine.has(k)) byLine.set(k, []); byLine.get(k).push(sg); }
    const shifts = [];
    for (const [at, line] of byLine) {
      line.sort((p, q) => p.lo - q.lo);
      // clusters of overlapping stretches
      let cl = [], hi = -Infinity, lo = Infinity;
      const flush = () => {
        const fixed = cl.filter((sg) => sg.fixed);
        const fixedKeys = new Set(fixed.map((sg) => sg.key));
        // a sibling running alongside a pinned leg of its own output stays on it
        const free = cl.filter((sg) => !sg.fixed && !fixedKeys.has(sg.key));
        for (const sg of cl) if (!sg.fixed && fixedKeys.has(sg.key)) fixed.push(sg);
        const ids = [...new Set(free.map((sg) => sg.key))];
        const group = ids.map((k) => free.filter((sg) => sg.key === k));
        if (fixed.length) group.push(fixed);
        if (ids.length && group.length > 1) {
          const order = laneOrder(group);
          // the room between the nearest cards on either side, along this stretch
          let left = -Infinity, right = Infinity;
          for (const r of rects) {
            if (lo0(r) + len0(r) <= lo || lo0(r) >= hi) continue;
            if (at0(r) + size0(r) <= at) left = Math.max(left, at0(r) + size0(r));
            else if (at0(r) >= at) right = Math.min(right, at0(r));
          }
          const n = order.length, pad = 5;
          if (fixed.length) {
            // lanes either side of the legs that can't move
            const f = order.indexOf(group.length - 1);
            let sp = WIRE_LANE;
            if (f > 0) sp = Math.min(sp, (at - left - pad) / f);
            if (f < n - 1) sp = Math.min(sp, (right - at - pad) / (n - 1 - f));
            sp = Math.max(2, sp);
            order.forEach((gi, lane) => { if (gi !== group.length - 1) for (const sg of group[gi]) shifts.push([sg, (lane - f) * sp]); });
          } else {
            const sp = Math.max(2, Math.min(WIRE_LANE, (right - left - 2 * pad) / (n - 1)));
            const half = ((n - 1) / 2) * sp;
            const c = Math.max(left + pad + half, Math.min(right - pad - half, at));
            order.forEach((gi, lane) => { const off = c - at + (lane - (n - 1) / 2) * sp; for (const sg of group[gi]) shifts.push([sg, off]); });
          }
        }
        cl = []; hi = -Infinity; lo = Infinity;
      };
      for (const sg of line) { if (sg.lo >= hi - 1) flush(); cl.push(sg); hi = Math.max(hi, sg.hi); lo = Math.min(lo, sg.lo); }
      flush();
    }
    for (const [sg, off] of shifts) { const pts = routes.get(sg.id); pts[sg.i][across] += off; pts[sg.i + 1][across] += off; }
  }
}

// group[g]: the legs of one wire on a shared line. Order the groups so that the legs that
// turn off one side are on that side: a leg turning right at a point where another wire is
// still running crosses it unless it is the righter one.
function laneOrder(group) {
  const n = group.length;
  // cost[a][b]: crossings when a is placed before (left of / above) b
  const cost = Array.from({ length: n }, () => new Array(n).fill(0));
  const runs = (gr, v) => gr.some((sg) => v > sg.lo + 0.5 && v < sg.hi - 0.5);
  for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) {
    if (a === b) continue;
    for (const sg of group[a]) for (const [v, side] of sg.ends) if (side > 0 && runs(group[b], v)) cost[a][b]++;
    for (const sg of group[b]) for (const [v, side] of sg.ends) if (side < 0 && runs(group[a], v)) cost[a][b]++;
  }
  const idx = [...Array(n).keys()];
  if (n <= 6) {
    let best = null, bestC = Infinity;
    const perm = (rest, acc, c) => {
      if (c >= bestC) return;
      if (!rest.length) { best = acc; bestC = c; return; }
      for (const r of rest) perm(rest.filter((x) => x !== r), [...acc, r], c + acc.reduce((s2, a) => s2 + cost[a][r], 0));
    };
    perm(idx, [], 0);
    return best;
  }
  return idx.sort((a, b) => cost[a][b] - cost[b][a]);
}

// An SVG path through the points with rounded corners, as wide as the legs allow.
function roundedPath(pts) {
  let d = `M ${pts[0].x} ${pts[0].y}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const p = pts[i - 1], q = pts[i], n = pts[i + 1];
    const l1 = Math.hypot(q.x - p.x, q.y - p.y), l2 = Math.hypot(n.x - q.x, n.y - q.y);
    const r = Math.min(WIRE_RADIUS, l1 / 2, l2 / 2);
    if (r < 0.5) { d += ` L ${q.x} ${q.y}`; continue; }
    const ax = q.x + ((p.x - q.x) / l1) * r, ay = q.y + ((p.y - q.y) / l1) * r;
    const bx = q.x + ((n.x - q.x) / l2) * r, by = q.y + ((n.y - q.y) / l2) * r;
    d += ` L ${ax} ${ay} Q ${q.x} ${q.y} ${bx} ${by}`;
  }
  const z = pts[pts.length - 1];
  return d + ` L ${z.x} ${z.y}`;
}

export { GRID, MAJOR, h, s, routeWires, roundedPath };
