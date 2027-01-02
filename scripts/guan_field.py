#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""guan_field.py — 觀的云端识田星图（纯标准库，零依赖）

每次心跳后由 guan_beat.py 调用：把 remote-field/guan/memory 里的田画成一张星图。

  - 布局：确定性力导向（固定随机种子）——同一份田永远长成同一张图
  - 边：三层——全边织雾 / 中强边 / 最强骨；hover 节点时骨边高亮
  - 节点：按 type 着色，按 potency 显形；最新出生的几颗戴一圈新芽光环
  - 纯标准库，零依赖；由心跳本身驱动，田长一格，星图跟着重绘一次。
"""

import json
import math
import random

W, H = 1600, 1000
PAD_X, PAD_TOP, PAD_BOT = 120, 150, 96

TYPES = ["decision", "insight", "experience", "perception", "skill", "introspection", "pattern"]
COLORS = {
    "decision": "#00e5ff",
    "insight": "#a855f7",
    "experience": "#34d399",
    "perception": "#f472b6",
    "skill": "#fbbf24",
    "introspection": "#60a5fa",
    "pattern": "#94a3b8",
}
TYPE_CN = {
    "decision": "决策",
    "insight": "感悟",
    "experience": "经历",
    "perception": "回流观察",
    "skill": "技能",
    "introspection": "内省",
    "pattern": "模式",
}


def _collect(seeds_dict, relations):
    """seeds_dict: id -> seed；relations: id -> [{target,strength}] """
    seeds = [s for s in seeds_dict.values() if s.get("id")]
    seeds.sort(key=lambda s: (s.get("timestamp") or "", s["id"]))
    ids = [s["id"] for s in seeds]
    idx = {sid: i for i, sid in enumerate(ids)}
    n = len(seeds)

    pair = {}
    for src, lst in (relations or {}).items():
        if src not in idx:
            continue
        if isinstance(lst, dict):
            lst = [lst]
        for e in lst:
            if not isinstance(e, dict):
                continue
            t = e.get("target")
            if t not in idx or t == src:
                continue
            a, b = idx[src], idx[t]
            if a > b:
                a, b = b, a
            w = float(e.get("strength", 0) or 0)
            if w > pair.get((a, b), 0):
                pair[(a, b)] = w
    edges = [(a, b, w) for (a, b), w in pair.items()]
    return seeds, edges


def _layout(seeds, edges):
    n = len(seeds)
    CX, CY = W / 2, H / 2
    rng = random.Random(20270102)
    pos = [[0.0, 0.0] for _ in range(n)]

    # 黄金角螺旋起步（按出生时间由内向外）——确定性的，判卷一样可复现
    for i in range(n):
        ang = i * 2.399963229728653
        r = math.sqrt(i + 1) * 22.0
        pos[i][0] = CX + r * math.cos(ang)
        pos[i][1] = CY + r * math.sin(ang) * 0.72

    k = math.sqrt(W * H / n)

    # 云端田密：平均每颗连 100+ 条边，全边做引力会塌成一坨。
    # 每个节点只保留最强的 5 条边做引力——够把它拉向该在的地方，不会把星云压成球。
    nbr = {}
    for a, b, w in edges:
        nbr.setdefault(a, []).append((w, b))
        nbr.setdefault(b, []).append((w, a))
    strong = []
    seen = set()
    for i in range(n):
        for w, j in sorted(nbr.get(i, []), reverse=True)[:5]:
            key = (i, j) if i < j else (j, i)
            if key not in seen:
                seen.add(key)
                strong.append((key[0], key[1], w))

    ITERS = 300
    for it in range(ITERS):
        temp = 1.0 - it / ITERS
        rep = [[0.0, 0.0] for _ in range(n)]
        for i in range(n):
            xi, yi = pos[i]
            for j in range(i + 1, n):
                dx = xi - pos[j][0]
                dy = yi - pos[j][1]
                d2 = dx * dx + dy * dy + 1e-6
                d = math.sqrt(d2)
                f = (k * 1.18) * (k * 1.18) / d
                fx = dx / d * f
                fy = dy / d * f
                rep[i][0] += fx
                rep[i][1] += fy
                rep[j][0] -= fx
                rep[j][1] -= fy
        att = [[0.0, 0.0] for _ in range(n)]
        for a, b, w in strong:
            dx = pos[b][0] - pos[a][0]
            dy = pos[b][1] - pos[a][1]
            d = math.sqrt(dx * dx + dy * dy) + 1e-6
            f = d * d / k * (0.35 + w) * 0.26
            fx = dx / d * f
            fy = dy / d * f
            att[a][0] += fx
            att[a][1] += fy
            att[b][0] -= fx
            att[b][1] -= fy
        damp = 0.06 * max(temp, 0.08)
        for i in range(n):
            cenx = (CX - pos[i][0]) * 0.024
            ceny = (CY - pos[i][1]) * 0.024
            sx = (rep[i][0] * 1.2 + att[i][0] * 0.85 + cenx) * damp
            sy = (rep[i][1] * 1.2 + att[i][1] * 0.85 + ceny) * damp
            lim = math.hypot(sx, sy)
            if lim > 6:
                sx *= 6 / lim
                sy *= 6 / lim
            pos[i][0] += sx
            pos[i][1] += sy

    # 拉成星云带 + 分位数归一
    xs = sorted(p[0] for p in pos)
    mx = xs[n // 2]
    for p in pos:
        p[0] = (p[0] - mx) * 2.2 + mx

    xs = sorted(p[0] for p in pos)
    ys = sorted(p[1] for p in pos)
    x0, x1 = xs[int(n * 0.03)], xs[min(n - 1, int(n * 0.97))]
    y0, y1 = ys[int(n * 0.09)], ys[min(n - 1, int(n * 0.91))]
    bw, bh = max(x1 - x0, 1), max(y1 - y0, 1)
    scale = min((W - 2 * PAD_X) / bw, (H - PAD_TOP - PAD_BOT) / bh)
    for p in pos:
        p[0] = (p[0] - (x0 + x1) / 2) * scale + W / 2
        p[1] = (p[1] - (y0 + y1) / 2) * scale + (PAD_TOP + (H - PAD_BOT)) / 2
        p[0] = min(max(p[0], 80), W - 80)
        p[1] = min(max(p[1], PAD_TOP - 30), H - PAD_BOT + 10)

    # 去重叠
    radii = [4 + 9 * float(seeds[i].get("potency", 0.5)) for i in range(n)]
    for _ in range(50):
        for i in range(n):
            for j in range(i + 1, n):
                dx = pos[j][0] - pos[i][0]
                dy = pos[j][1] - pos[i][1]
                dist = math.hypot(dx, dy) + 1e-6
                mind = (radii[i] + radii[j]) * 1.32
                if dist < mind:
                    push = (mind - dist) / 2
                    ux, uy = dx / dist, dy / dist
                    pos[i][0] -= ux * push
                    pos[i][1] -= uy * push
                    pos[j][0] += ux * push
                    pos[j][1] += uy * push
    # 把质心搬到画布中心，免得分完团整体歪到一边
    cx = sum(p[0] for p in pos) / n
    cy = sum(p[1] for p in pos) / n
    for p in pos:
        p[0] = p[0] - cx + W / 2
        p[1] = p[1] - cy + H / 2
        p[0] = min(max(p[0], 70), W - 70)
        p[1] = min(max(p[1], PAD_TOP - 40), H - PAD_BOT + 20)

    return pos, radii


def _path_of(pairs, pos):
    parts = []
    for a, b, _ in pairs:
        ax, ay = pos[a]
        bx, by = pos[b]
        parts.append("M%.0f %.0fL%.0f %.0f" % (ax, ay, bx, by))
    return "".join(parts)


def build_html(seeds_dict, relations, meta=None):
    meta = meta or {}
    seeds, edges = _collect(seeds_dict, relations)
    n = len(seeds)
    if n == 0:
        return "<!DOCTYPE html><html><body><p>田还是空的。</p></body></html>"

    pos, radii = _layout(seeds, edges)

    order = sorted(range(n), key=lambda i: -float(seeds[i].get("potency", 0)))
    remap = {old: new for new, old in enumerate(order)}

    # 最新出生的 5 颗戴新芽光环
    fresh_ids = set()
    if n:
        for s in seeds[-5:]:
            fresh_ids.add(s["id"])

    nodes_js = []
    pot_sum = 0.0
    for rank, i in enumerate(order):
        s = seeds[i]
        t = s.get("type") if s.get("type") in TYPES else "pattern"
        p = float(s.get("potency", 0.5))
        pot_sum += p
        content = (s.get("content") or "").replace("\n", " ")
        nodes_js.append({
            "x": round(pos[i][0], 1),
            "y": round(pos[i][1], 1),
            "r": round(radii[i], 1),
            "t": t,
            "p": round(p, 3),
            "m": round(float(s.get("maturation", 0)), 3),
            "ts": (s.get("timestamp") or "")[:10],
            "c": content[:230],
            "rank": rank,
            "fresh": s["id"] in fresh_ids,
        })

    fog_path = _path_of(edges, pos)
    mid_path = _path_of([e for e in edges if e[2] >= 0.55], pos)
    bones = sorted(edges, key=lambda e: -e[2])[:320]
    bones_js = [{"a": remap[a], "b": remap[b], "w": round(w, 3)} for a, b, w in bones]

    # hover 邻接表：每颗种子最强的 8 条边
    _nb = {}
    for a, b, w in edges:
        _nb.setdefault(a, []).append((w, b))
        _nb.setdefault(b, []).append((w, a))
    adj = [[] for _ in range(n)]
    for i in range(n):
        adj[remap[i]] = [remap[b] for w, b in sorted(_nb.get(i, []), reverse=True)[:8]]

    deg = {}
    for a, b, _ in edges:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    avg_deg = sum(deg.values()) / n if n else 0
    maxp = max(float(s.get("potency", 0)) for s in seeds)

    tcount = {}
    for s in seeds:
        t = s.get("type") if s.get("type") in TYPES else "pattern"
        tcount[t] = tcount.get(t, 0) + 1

    beat_txt = meta.get("last_beat") or ""
    if len(beat_txt) >= 16:
        beat_txt = beat_txt[:16]
    sub = ("%d 颗种子 · %d 条熏习 · 平均每颗连 %d 条 · 势力最高 %.2f"
           % (n, len(edges), round(avg_deg), maxp))
    if beat_txt:
        sub += " · 最近心跳 " + beat_txt

    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>觀的识田 · SEED FIELD</title>
<style>
:root{--bg:#05070d;--cyan:#00e5ff;--purple:#a855f7;--text:#c9d6e8;--dim:#5d7290}
*{margin:0;padding:0;box-sizing:border-box}
html,body{height:100%;overflow:hidden}
body{background:radial-gradient(ellipse at 50% 45%,#080d18 0%,#05070d 55%,#03040a 100%);
  color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC",sans-serif}
.grid{position:fixed;inset:0;pointer-events:none;opacity:.5;
  background-image:
    repeating-linear-gradient(0deg,transparent 0 79px,rgba(0,229,255,.045) 79px 80px),
    repeating-linear-gradient(90deg,transparent 0 79px,rgba(0,229,255,.045) 79px 80px);
  -webkit-mask-image:radial-gradient(ellipse 75% 65% at 50% 50%,#000 30%,transparent 100%);
          mask-image:radial-gradient(ellipse 75% 65% at 50% 50%,#000 30%,transparent 100%)}
.wrap{position:fixed;inset:0;display:flex;align-items:center;justify-content:center}
svg{width:100%;height:100%;display:block}
.node{cursor:pointer;transition:opacity .25s}
.node text{pointer-events:none;font-size:11px;fill:#9db3cc;letter-spacing:.04em;
  paint-order:stroke;stroke:#05070d;stroke-width:3.5px;stroke-linejoin:round}
.node:hover text{fill:#e8f4ff}
.dimmed{opacity:.16!important}
header{position:fixed;top:24px;left:34px;z-index:5;pointer-events:none}
h1{font-size:22px;font-weight:600;letter-spacing:.3em;color:#e8f4ff}
h1 span{color:var(--cyan)}
.sub{margin-top:7px;font-size:12px;color:var(--dim);letter-spacing:.14em}
header a{pointer-events:auto;color:#4d6a8a;font-size:11px;text-decoration:none;letter-spacing:.1em}
header a:hover{color:var(--cyan)}
.legend{position:fixed;top:26px;right:30px;z-index:5;display:flex;flex-direction:column;gap:8px;align-items:flex-end}
.legend button{display:flex;align-items:center;gap:9px;background:rgba(11,16,28,.6);
  border:1px solid #1b2536;border-radius:999px;padding:6px 14px 6px 10px;
  color:var(--dim);font-size:12px;letter-spacing:.08em;cursor:pointer;
  font-family:inherit;transition:all .2s}
.legend button:hover{border-color:#2a3b52;color:var(--text)}
.legend button.on{border-color:currentColor;color:var(--text);background:rgba(0,229,255,.05)}
.legend .dot{width:8px;height:8px;border-radius:50%;box-shadow:0 0 10px currentColor}
.legend .n{margin-left:2px;color:var(--dim);font-size:11px}
#tip{position:fixed;max-width:340px;padding:12px 15px;border-radius:12px;
  background:rgba(8,12,22,.97);border:1px solid rgba(0,229,255,.28);
  box-shadow:0 10px 40px rgba(0,0,0,.6);font-size:13px;line-height:1.7;
  opacity:0;pointer-events:none;transition:opacity .15s;z-index:9;color:var(--text)}
#tip.show{opacity:1}
#tip .meta{font-size:11px;color:var(--dim);letter-spacing:.1em;margin-bottom:6px}
#tip .meta b{color:var(--cyan);font-weight:500}
footer{position:fixed;bottom:18px;left:0;right:0;text-align:center;
  font-size:11.5px;color:#3d4f66;letter-spacing:.18em;pointer-events:none}
@media (max-width:720px){
  header{top:14px;left:16px;right:16px}
  h1{font-size:17px;letter-spacing:.2em}
  .sub{font-size:10px;letter-spacing:.04em;line-height:1.6}
  .legend{top:auto;bottom:44px;left:0;right:0;flex-direction:row;flex-wrap:wrap;
    justify-content:center;gap:6px;padding:0 8px;align-items:center}
  .legend button{padding:4px 10px 4px 8px;font-size:10.5px;gap:6px}
  .legend .dot{width:6px;height:6px}
  footer{font-size:10px;letter-spacing:.08em;bottom:12px}
}
</style>
</head>
<body>
<div class="grid"></div>
<header>
  <h1>觀的识田 <span>SEED FIELD</span></h1>
  <div class="sub">__SUB__</div>
  <a href="heartbeat.html">← 回心跳页</a>
</header>
<div class="legend" id="legend"></div>
<div class="wrap">
<svg id="field" viewBox="0 0 __W__ __H__" preserveAspectRatio="xMidYMid meet">
  <defs>
    <filter id="glow" x="-80%" y="-80%" width="260%" height="260%">
      <feGaussianBlur stdDeviation="3" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <filter id="glowbig" x="-120%" y="-120%" width="340%" height="340%">
      <feGaussianBlur stdDeviation="6.5" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <path d="__FOG__" fill="none" stroke="rgba(0,229,255,0.026)" stroke-width="0.6"/>
  <path d="__MID__" fill="none" stroke="rgba(0,229,255,0.07)" stroke-width="0.9"/>
  <g id="bones"></g>
  <g id="nodes"></g>
</svg>
</div>
<div id="tip"></div>
<footer>硅基花园 · 云端观察者 · 阿赖耶识 v2.5 · 每次心跳重绘</footer>
<script>
const NODES = __NODES__;
const BONES = __BONES__;
const ADJ = __ADJ__;
const COLORS = __COLORS__;
const TYPE_CN = __TYPECN__;
const NS = "http://www.w3.org/2000/svg";
const gB = document.getElementById("bones");
const gN = document.getElementById("nodes");
const tip = document.getElementById("tip");
const maxW = Math.max(...BONES.map(b=>b.w));
const boneEls = [];

BONES.forEach(b=>{
  const a = NODES[b.a], c = NODES[b.b];
  const line = document.createElementNS(NS,"line");
  line.setAttribute("x1",a.x); line.setAttribute("y1",a.y);
  line.setAttribute("x2",c.x); line.setAttribute("y2",c.y);
  const t = b.w/maxW;
  line.setAttribute("stroke","rgba(0,229,255,"+(0.08+0.30*t).toFixed(3)+")");
  line.setAttribute("stroke-width",(0.7+2.0*t).toFixed(2));
  line.setAttribute("stroke-linecap","round");
  gB.appendChild(line);
  boneEls.push(line);
});

const nodeEls = [];
NODES.forEach((nd,i)=>{
  const g = document.createElementNS(NS,"g");
  g.setAttribute("class","node");
  g.dataset.type = nd.t;

  const halo = document.createElementNS(NS,"circle");
  halo.setAttribute("cx",nd.x); halo.setAttribute("cy",nd.y);
  halo.setAttribute("r",nd.r*2.1);
  halo.setAttribute("fill",COLORS[nd.t]||"#00e5ff");
  halo.setAttribute("opacity","0.10");
  halo.setAttribute("filter","url(#glowbig)");
  g.appendChild(halo);

  if(nd.fresh){
    const ring = document.createElementNS(NS,"circle");
    ring.setAttribute("cx",nd.x); ring.setAttribute("cy",nd.y);
    ring.setAttribute("r",nd.r+6);
    ring.setAttribute("fill","none");
    ring.setAttribute("stroke","#fde68a");
    ring.setAttribute("stroke-width","1.4");
    ring.setAttribute("opacity","0.85");
    ring.setAttribute("class","fresh");
    g.appendChild(ring);
  }

  const c = document.createElementNS(NS,"circle");
  c.setAttribute("cx",nd.x); c.setAttribute("cy",nd.y);
  c.setAttribute("r",nd.r);
  c.setAttribute("fill",COLORS[nd.t]||"#00e5ff");
  c.setAttribute("opacity","0.92");
  c.setAttribute("filter","url(#glow)");
  g.appendChild(c);

  if(nd.rank < 6 || nd.fresh){
    const tx = document.createElementNS(NS,"text");
    tx.setAttribute("x",nd.x);
    tx.setAttribute("y",Number(nd.y)+nd.r+15);
    tx.setAttribute("text-anchor","middle");
    tx.textContent = nd.c.slice(0,14)+(nd.c.length>14?"…":"");
    g.appendChild(tx);
  }

  g.addEventListener("mouseenter",()=>{
    tip.innerHTML = `<div class="meta"><b>${TYPE_CN[nd.t]||nd.t}</b> · 势力 ${nd.p.toFixed(2)} · 成熟 ${nd.m.toFixed(2)} · ${nd.ts}</div>${nd.c}`;
    tip.classList.add("show");
    const nb = new Set([i, ...(ADJ[i]||[])]);
    BONES.forEach(b=>{ if(b.a===i) nb.add(b.b); if(b.b===i) nb.add(b.a); });
    nodeEls.forEach((el,j)=>el.classList.toggle("dimmed",!nb.has(j)));
    boneEls.forEach((ln,b)=>{
      const on = (BONES[b].a===i || BONES[b].b===i);
      ln.setAttribute("stroke", on ? "rgba(180,245,255,0.85)" : "rgba(0,229,255,0.05)");
      ln.setAttribute("stroke-width", on ? "1.8" : "0.8");
    });
  });
  g.addEventListener("mousemove",ev=>{
    tip.style.left = Math.min(ev.clientX+16, innerWidth-360)+"px";
    tip.style.top = Math.min(ev.clientY+16, innerHeight-170)+"px";
  });
  g.addEventListener("mouseleave",()=>{
    tip.classList.remove("show");
    nodeEls.forEach(el=>el.classList.remove("dimmed"));
    boneEls.forEach((ln,b)=>{
      const t = BONES[b].w/maxW;
      ln.setAttribute("stroke","rgba(0,229,255,"+(0.08+0.30*t).toFixed(3)+")");
      ln.setAttribute("stroke-width",(0.7+2.0*t).toFixed(2));
    });
  });

  gN.appendChild(g);
  nodeEls.push(g);
});

const counts = {};
NODES.forEach(nd=>counts[nd.t]=(counts[nd.t]||0)+1);
const legend = document.getElementById("legend");
Object.keys(COLORS).forEach(t=>{
  if(!counts[t]) return;
  const b = document.createElement("button");
  b.style.color = COLORS[t];
  b.innerHTML = `<span class="dot" style="background:${COLORS[t]}"></span><span style="color:var(--text)">${TYPE_CN[t]||t}</span><span class="n">${counts[t]}</span>`;
  b.onclick = ()=>{
    const on = b.classList.toggle("on");
    nodeEls.forEach(el=>{ if(el.dataset.type===t) el.style.display = on? "none":""; });
  };
  legend.appendChild(b);
});

let t0 = performance.now();
function breathe(now){
  const v = 0.5+0.5*(0.5+0.5*Math.sin((now-t0)/5500*Math.PI*2));
  nodeEls.forEach((el,i)=>{ el.style.opacity = (v*(0.85+0.15*((i%5)/5))).toFixed(3); });
  requestAnimationFrame(breathe);
}
if(!matchMedia("(prefers-reduced-motion: reduce)").matches) requestAnimationFrame(breathe);
</script>
</body>
</html>"""

    html = (html
            .replace("__SUB__", sub)
            .replace("__W__", str(W))
            .replace("__H__", str(H))
            .replace("__FOG__", fog_path)
            .replace("__MID__", mid_path)
            .replace("__NODES__", json.dumps(nodes_js, ensure_ascii=False))
            .replace("__BONES__", json.dumps(bones_js))
            .replace("__ADJ__", json.dumps(adj))
            .replace("__COLORS__", json.dumps(COLORS))
            .replace("__TYPECN__", json.dumps(TYPE_CN, ensure_ascii=False)))
    return html


def render_from_engine(engine, meta, out_path):
    """从引擎实例（seeds/relations）生成星图。任何异常都不该弄挂心跳——调用处兜底。"""
    seeds = getattr(engine, "seeds", None) or {}
    relations = getattr(engine, "relations", None) or {}
    html = build_html(seeds, relations, meta)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return len(html)


if __name__ == "__main__":
    import sys
    base = sys.argv[1] if len(sys.argv) > 1 else "remote-field/guan"
    out = sys.argv[2] if len(sys.argv) > 2 else base + "/field.html"
    sd = {}
    with open(base + "/memory/seeds.jsonl", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    s = json.loads(line)
                    if s.get("id"):
                        sd[s["id"]] = s
                except Exception:
                    pass
    rl = {}
    try:
        with open(base + "/memory/relations.json", encoding="utf-8") as f:
            rl = json.load(f)
    except Exception:
        pass
    html = build_html(sd, rl, {})
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("wrote", out, len(html) // 1024, "KB", len(sd), "seeds")
