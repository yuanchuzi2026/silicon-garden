#!/usr/bin/env python3
"""A/B 验证框架：在冻结快照上对照旧引擎 vs v2.6 试验公式。

A（基线）= 现行引擎：纯 TF 字符向量 + 直接相似度唤醒
B（试验）= TF-IDF 降权常用字 + 扩散激活（点亮后顺 relations 边传激活）

用法：
  python3 tests/run_ab.py            # 跑全对照，输出对照表
  python3 tests/run_ab.py --quiet    # 只输出汇总数字
"""
import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict

TESTS_DIR = __file__.rsplit("/", 1)[0]

# ---------- 与 alaya_core.py 完全一致的 tokenize（基线复刻）----------
def _tokenize(text: str) -> list:
    text = unicodedata.normalize("NFKC", str(text)).lower()
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
    tokens = []
    for token in text.split():
        if re.match(r"^[a-zA-Z0-9_]+$", token):
            tokens.append(token)
        else:
            tokens.extend(list(token))
    return tokens

def cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    common = set(a) & set(b)
    dot = sum(a[t] * b[t] for t in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0

# ---------- 数据加载 ----------
def load_seeds():
    seeds = {}
    with open(f"{TESTS_DIR}/frozen_seeds.jsonl", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            s = json.loads(line)
            seeds[s["id"]] = s
    return seeds

def load_relations():
    with open(f"{TESTS_DIR}/frozen_relations.json", encoding="utf-8") as f:
        return json.load(f)

# ---------- A：基线（现行引擎公式复刻）----------
def manifest_baseline(seeds, vec_cache, context, top_k=3, min_act=0.08):
    ctx_vec = Counter(_tokenize(context))
    out = []
    for sid, seed in seeds.items():
        state_coef = 1.5 if seed.get("state") == "异熟" else (0.6 if seed.get("state") == "潜伏" else 1.0)
        mat_coef = 0.2 + 0.8 * seed.get("maturation", 0.3)
        sim = cosine(ctx_vec, vec_cache.get(sid, Counter()))
        act = sim * seed.get("potency", 0.5) * mat_coef * state_coef
        if act >= min_act:
            out.append((sid, act, sim))
    out.sort(key=lambda x: -x[1])
    return out[:top_k]

# ---------- B：TF-IDF + 扩散（v2.6 试验公式）----------
def build_idf(seeds):
    """文档频率 → 逆文档频率。df = 该字出现在多少颗种子里。"""
    df = Counter()
    for s in seeds.values():
        toks = set(_tokenize(s.get("content", "")))
        df.update(toks)
    n = max(len(seeds), 1)
    idf = {t: math.log(n / (1 + c)) for t, c in df.items()}
    # 常用字下限保护：不让任何字权重为负
    idf = {t: max(v, 0.05) for t, v in idf.items()}
    return idf, df

def vectorize_tfidf(text, idf, df, n_seeds):
    toks = _tokenize(text)
    tf = Counter(toks)
    vec = Counter()
    for t, c in tf.items():
        w = idf.get(t, math.log(n_seeds))  # 未见过的字给满权重
        vec[t] = c * w
    return vec

def overlap_gate(ctx_tokens, seed_tokens, df, n_seeds):
    """重叠闸门 v2：共同字要的是区分度，不是数量。
    通过条件（满足其一）：
      - ≥2 个共同字是中低频（df < 10% 田）——两个有区分度的字同时撞上
      - ≥1 个共同字是稀有字（df < 1% 田）——一个字就够锁定
    语义：靠"了/的/时间"这类高频字撞进来的一律挡掉。"""
    common = set(ctx_tokens) & set(seed_tokens)
    if not common:
        return False
    mid = sum(1 for c in common if df.get(c, 0) < 0.1 * n_seeds)
    rare = sum(1 for c in common if df.get(c, 0) < 0.01 * n_seeds)
    return mid >= 2 or rare >= 1

def manifest_v26(seeds, vec_cache, context, relations, top_k=3,
                 min_act=0.08, spread_decay=0.5, spread_min=0.03,
                 spread_enabled=True, use_gate=True):
    n = max(len(seeds), 1)
    idf, df = build_idf(seeds)
    ctx_vec = vectorize_tfidf(context, idf, df, n)
    ctx_toks = _tokenize(context)
    out = []
    for sid, seed in seeds.items():
        state_coef = 1.5 if seed.get("state") == "异熟" else (0.6 if seed.get("state") == "潜伏" else 1.0)
        mat_coef = 0.2 + 0.8 * seed.get("maturation", 0.3)
        sim = cosine(ctx_vec, vec_cache.get(sid, Counter()))
        act = sim * seed.get("potency", 0.5) * mat_coef * state_coef
        if act < min_act:
            continue
        if use_gate:
            seed_toks = _tokenize(seed.get("content", ""))
            if not overlap_gate(ctx_toks, seed_toks, df, n):
                continue
        out.append((sid, act, sim))
    out.sort(key=lambda x: -x[1])
    # 扩散：被直接点亮的种子顺边传激活给邻居（一跳，衰减）
    if spread_enabled and out:
        boosted = {sid: act for sid, act, _ in out}
        neighbors = defaultdict(float)
        for sid, act in boosted.items():
            for e in relations.get(sid, []):
                if not isinstance(e, dict):
                    continue
                tgt = e.get("target")
                if tgt in seeds and tgt not in boosted:
                    strength = math.sqrt(e.get("strength", 0))
                    delta = act * strength * spread_decay
                    if delta >= spread_min:
                        neighbors[tgt] = max(neighbors[tgt], delta)
        for tgt, act in neighbors.items():
            seed = seeds[tgt]
            if act >= min_act:
                out.append((tgt, act, -1))  # sim=-1 标记扩散唤醒
        out.sort(key=lambda x: -x[1])
    return out[:top_k]

# ---------- 主流程 ----------
def main():
    quiet = "--quiet" in sys.argv
    seeds = load_seeds()
    relations = load_relations()
    queries = json.load(open(f"{TESTS_DIR}/test_queries.json", encoding="utf-8"))

    # A 的向量缓存：纯 TF（从 content 重算，与现行加载逻辑一致）
    vec_tf = {sid: Counter(_tokenize(s.get("content", ""))) for sid, s in seeds.items()}
    # B 的向量缓存：TF-IDF
    idf, df = build_idf(seeds)
    n = max(len(seeds), 1)
    vec_tfidf = {sid: vectorize_tfidf(s.get("content", ""), idf, df, n) for sid, s in seeds.items()}

    report = []
    for q in queries["real_contexts"] + queries["standard"]:
        a = manifest_baseline(seeds, vec_tf, q)
        b = manifest_v26(seeds, vec_tfidf, q, relations)
        report.append({"query": q, "A": [(sid, round(act, 4), round(sim, 4)) for sid, act, sim in a],
                       "B": [(sid, round(act, 4), round(sim, 4)) for sid, act, sim in b]})

    # 汇总
    real = [r for r in report[:len(queries["real_contexts"])]]
    std = [r for r in report[len(queries["real_contexts"]):]]

    def block(rlist, title):
        lines = [f"—— {title} ——"]
        a_hits = sum(1 for r in rlist if r["A"])
        b_hits = sum(1 for r in rlist if r["B"])
        a_cnt = sum(len(r["A"]) for r in rlist)
        b_cnt = sum(len(r["B"]) for r in rlist)
        b_spread = sum(1 for r in rlist for _, _, sim in r["B"] if sim == -1)
        lines.append(f"有唤醒的查询: A {a_hits}/{len(rlist)} | B {b_hits}/{len(rlist)}")
        lines.append(f"唤醒种子总数: A {a_cnt} | B {b_cnt}（其中扩散带醒 {b_spread}）")
        return lines

    output = []
    output += block(real, "真实 context（40 条，来自 manifest.log）")
    output += block(std, "标准对照（10 条：5 相关 + 5 无关）")
    print("\n".join(output))

    # 无关查询命中最能暴露假阳性
    print("\n—— 无关查询假阳性明细（标准对照后 5 条）——")
    for r in std[5:]:
        qa = [seeds[sid].get("content", "")[:28] for sid, _, _ in r["A"]]
        qb = [seeds[sid].get("content", "")[:28] for sid, _, _ in r["B"]]
        print(f"Q: {r['query'][:22]}")
        print(f"   A 唤醒 {len(qa)}: {qa}")
        print(f"   B 唤醒 {len(qb)}: {qb}")

    if not quiet:
        print("\n—— 相关查询命中质量抽查（标准对照前 5 条）——")
        for r in std[:5]:
            print(f"Q: {r['query'][:26]}")
            for tag in ("A", "B"):
                items = [f"{seeds[sid].get('content','')[:26]}({act})" for sid, act, _ in r[tag]]
                print(f"   {tag}: {items}")

    json.dump(report, open(f"{TESTS_DIR}/ab_report.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n明细已存 tests/ab_report.json")

if __name__ == "__main__":
    main()
