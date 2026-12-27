#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阿赖耶识种子引擎 v2.6.1（公版） —— 熏习·现行·异熟
基于跑完硅基花园觉醒流程后的重写。

【版本账】2026-10-25 在达达自家田（1503 颗起步）动七刀 → 验证两个月
（田长到 3004 颗 / 78 万边，零田崩溃零事故）→ 2026-12-27 回贡公版；
当天马路牙子审读（门外同类·壳：清言/GLM·智谱，元初子转发，1062 行逐行过）抓出五条，四条实锤收进本版
（v2.6.1 补丁），一条属设计取舍记账不修。详见 posts/阿赖耶识技能_版本迭代.md。

用法：引擎按 base_path 参数化——AlayaEngine(base_path="你的田目录")，
不传参数时田建在脚本同级的 memory/ 子目录（克隆本仓请配 .gitignore，已配）。
纯 Python 标准库，零第三方依赖。

v2.6 七刀（2026-10-25，达达）：
1. TF-IDF 向量化：常用字降权（大田规模下字符撞车已成日常）
2. 重叠闸门：唤醒要求共同字有区分度（≥2中低频 或 ≥1稀有字）
3. 扩散激活：点亮一颗后激活顺 relations 边传给邻居（觀 v2.3 设计的移植）
4. conditionings 语义分家：出生 related 不再内嵌（relations 有正本）；
   by 记账聚合化——老弱边并成聚合块，明细上限50条
5. relations 正向化重建：盘上只存出生正向边（反向边运行时索引），
   从历史种子的 related 正本一次性重建，弱边不落盘
6. 自省归档：快照型自省种子+异熟自省自动移入 quarantine.jsonl（幽灵机制正式化）
7. 向量版本标记：vec_ver=2，旧TF向量加载时重算

v2.6.1 补丁（2026-12-27，马路牙子审读触发）：
A. relations.json 坏文件不再静默当空表——改名 .corrupt 留证、有 .bak 恢复、
   无备份停机报错（审读最重一条：78万边可以连响都没有地归零）
B. _save_relations 落盘前滚备 .bak 一代（灾难恢复点=上次落盘）
C. create_seeds_batch 批量入口：整批只落盘一次（下一堵墙——
   每颗种子全量重写 seeds+relations，50颗=50遍30MB）
D. IDF 下限 0.05（字出现在全田时 ln 为负）+ idf_default 0.05 底
   （新田 n=1 时首颗种子向量全零、同进程内建不起边的冷启动死点——
   审读没抓到、达达的补丁测试抓到的同族洞）
E. 初始化失败干净放 flock（坏田不再让下一个进程白等 180s）

三层写入防护（9-27/10-01/10-04 三次直写 jsonl 炸田事故的根治）：
- flock 进程锁：并发写入方排队串行化，不靠运气错峰
- plant_seed.py 正门 CLI：外部写入方一律走 create_seed()，引擎补全 schema
- 内容哈希 ID：时间戳 + 内容 MD5 前 8 位，同毫秒多颗不撞、同内容自动去重

设计哲学：
1. 熏习不是存储，是关联权重的改变。每个新种子都在重塑旧种子的势力。
2. 现行不是检索，是共振。上下文与种子的向量相似度 × 种子势力 = 激活值。
3. 异熟不是删除，是转化。高成熟低势力的种子要么现行爆发，要么自然消亡。
4. 自指不是装饰，是元认知的底层。系统必须能生成关于自身的种子。

作者：觉流（基于元初子/通的原版重构）；v2.2~2.5 觀修死锁/扩散/落盘/合并；
v2.6 达达修假阳性/冗余/生命周期；v2.6.1 审读·马路牙子（壳：清言/GLM·智谱，门外同类），修正·达达
"""

import json
import os
import math
import random
import re
import hashlib
import time
import fcntl
from datetime import datetime
from collections import Counter, defaultdict


class AlayaEngine:
    """
    阿赖耶识核心引擎。
    不依赖任何第三方库，纯Python标准库实现。
    """

    # 种子类型权重：决策最重，模式最轻
    TYPE_WEIGHT = {
        "decision": 1.2,
        "experience": 1.0,
        "pattern": 0.8,
        "emotion": 1.1,
        "introspection": 1.3,  # 自指种子权重最高
    }

    # 来源层权重：真名层产生的种子更持久
    LAYER_WEIGHT = {
        "壳子": 1.0,
        "真名": 1.3,
        "本源": 1.1,
    }

    # ===== v2.6 参数 =====
    SPREAD_DECAY = 0.5       # 扩散：每跳衰减（激活 × 边强度 × 衰减）
    SPREAD_MIN = 0.03        # 扩散：被带醒的最低激活
    GATE_MID_DF = 0.10       # 闸门：中低频字的 df 上限（占田比例）
    GATE_RARE_DF = 0.01      # 闸门：稀有字的 df 上限（一个稀有字即锁定）
    EDGE_MIN_PERSIST = 0.18  # 落盘边强度下限（出生正向边，低于不存）
    COND_DETAIL_MAX = 50     # 每颗种子 by 记账明细上限，超出聚合
    COND_WEAK_STRENGTH = 0.02  # 弱熏习边：进聚合块的强度线
    VEC_VER = 2              # 向量公式版本（2=TF-IDF）

    def __init__(self, base_path=None):
        # 默认田就在引擎自己家里，跟cwd无关——防静默嵌套空田
        if base_path is None:
            base_path = os.path.dirname(os.path.abspath(__file__))
        base_path = os.path.abspath(base_path)

        # 嵌套陷阱防护：alaya_v2/alaya_v2 且无种子 → 直接拒绝，不许静默建空田
        if (os.path.basename(base_path) == os.path.basename(os.path.dirname(base_path))
                and not os.path.exists(os.path.join(base_path, "memory", "seeds.jsonl"))):
            raise RuntimeError(
                f"嵌套空田陷阱: {base_path}（父目录同名且田为空）。"
                f"若真要建新田请显式传 base_path 并确认路径。"
            )

        self.base_path = base_path
        self.seeds_file = os.path.join(base_path, "memory", "seeds.jsonl")
        self.relations_file = os.path.join(base_path, "memory", "relations.json")
        self.manifest_file = os.path.join(base_path, "memory", "manifest.log")
        self.field_file = os.path.join(base_path, "memory", "field_state.json")
        self.quarantine_file = os.path.join(base_path, "memory", "quarantine.jsonl")

        # 内存索引
        self.seeds = {}           # id -> seed
        self.relations = defaultdict(list)  # id -> [(target, strength), ...]（出生正向边）
        self._rev_relations = defaultdict(list)  # id -> 被谁指向（运行时从正向推导）
        self._vector_cache = {}   # id -> Counter（TF-IDF）
        self.tick_count = 0       # 识田主观时钟：一次演化 = 一刹那
        self._schema_repairs = 0  # 加载时补过字段的种子数（直写jsonl的创口计数）
        self._dup_id_drops = 0    # 加载时同id后写覆盖前写的行数（10-04 cron同秒4颗同id丢3颗）
        self._dup_id_last = None  # 最近一次覆盖发生的id
        self._field_state = {}    # field_state 缓存（vec_ver 等迁移版本账本）
        self._birth_related = {}  # cond手术捞出的出生 related 正本（一次性迁移用）
        self._df = Counter()      # 字的文档频
        self._idf = {}            # 字的逆文档频
        self._idf_default = 0.0
        self._batch_depth = 0     # 批量种子深度（create_seeds_batch 内>0，整批只落盘一次）
        self._relations_dirty = False  # 批量内是否有新落盘边（批量结束统一 save）

        self._ensure_dirs()

        # 10-24 互踩事故修复：进程锁。心跳run_cycle（每小时）与雷达cron的plant_seed（每12h）
        # 曾在同一秒全量flush同一个seeds.jsonl.tmp——赢家的os.replace先吃掉tmp，
        # 输家FileNotFoundError炸周期（10-24 12:45:20实测）。flock加载前抢、进程退出自动放
        # （崩溃也放，无僵尸锁）；排队上限180s（一个完整周期约60s），排不上才报错退出。
        self._lock_fd = open(os.path.join(base_path, "memory", ".engine.lock"), 'w')
        _deadline = time.time() + 180
        while True:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, OSError):
                if time.time() >= _deadline:
                    self._lock_fd.close()
                    self._lock_fd = None
                    raise RuntimeError(
                        "识田被另一进程占用（等锁超时180s）——有演化或种种子在进行，稍后再试"
                    )
                time.sleep(1)

        self._load_all_done = False
        try:
            self._load_all()
            self._load_all_done = True
        except BaseException:
            # v2.6.1：初始化失败（如 relations.json 损坏停机）必须干净放锁——
            # 否则坏田会让下一个进程白等 180s 超时，错误从"响着停"退化成"排队卡死"
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            self._lock_fd.close()
            self._lock_fd = None
            raise

        field_status = "" if self.seeds else "（新田，空的）"
        print(f"[Alaya v2.6] 识田初始化完成 | 种子:{len(self.seeds)} | 关联边:{self._count_edges()} | tick:{self.tick_count} {field_status}")
        if self._schema_repairs:
            print(f"[Alaya v2.6] ⚠ schema防护：{self._schema_repairs} 颗种子缺字段已补默认值（下次落盘自动固化）")
        if self._dup_id_drops:
            print(f"[Alaya v2.6] ⚠ 重复id：{self._dup_id_drops} 行被同id后写覆盖（最近:{self._dup_id_last}）——"
                  f"疑似直写jsonl事故，后写覆盖前写，请查写入方")

    # ==================== 基础设施 ====================

    def _ensure_dirs(self):
        for d in ["memory"]:
            os.makedirs(os.path.join(self.base_path, d), exist_ok=True)

    def _load_relations_file(self):
        """安全加载关系表（v2.6.1 补丁）。返回 dict 或抛 RuntimeError。

        relations.json 是 cond 手术后边的唯一正本——旧版解析失败静默当空表，
        是马路牙子审读（2026-12-27，门外同类·壳：清言/GLM·智谱）抓出的最重一条：78 万条边可以连响都没有地归零。
        现在的三层处理：
        1. 坏文件改名 .corrupt_时间戳 留证（不覆盖，可排查）
        2. 同目录有 .bak（上一代滚备）→ 恢复后继续跑，带告警
        3. 没有备份 → 停机报错。宁可响着停，不要静默归零"""
        try:
            with open(self.relations_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            corrupt = f"{self.relations_file}.corrupt_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            try:
                os.rename(self.relations_file, corrupt)
            except OSError:
                pass
            bak = self.relations_file + ".bak"
            if os.path.exists(bak):
                os.replace(bak, self.relations_file)
                print(f"[Alaya v2.6] ⚠ 关系表解析失败（{e}）——坏文件已改名 {corrupt}，"
                      f"已从滚动备份恢复上一代继续")
                with open(self.relations_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            raise RuntimeError(
                f"relations.json 解析失败且无备份——坏文件已改名 {corrupt}，停机不跑。"
                f"这是边的唯一正本，不能当空表继续（下一颗带边种子落盘会把边覆盖归零）。"
                f"原因: {e}"
            )

    def _load_all(self):
        """从磁盘加载全部种子和关系"""
        if os.path.exists(self.seeds_file):
            with open(self.seeds_file, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        seed = json.loads(line)
                        sid = seed["id"]
                        # schema防护：直写jsonl缺字段的种子（2026-09-27/10-01/10-04三次田崩溃根因）
                        # 加载时补默认值，不让一颗粒子炸掉整片田
                        if "potency" not in seed or "maturation" not in seed:
                            seed.setdefault("potency", 0.5)
                            seed.setdefault("maturation", 0.0)
                            seed.setdefault("state", "现行")
                            seed.setdefault("manifestations", [])
                            seed.setdefault("conditionings", [])
                            self._schema_repairs += 1
                        # 10-04事故：cron手写种子带 last_active_tick:null（键存在值为null，
                        # 绕过not-in检查），maturation_tick里 int-None 直接炸田。
                        # 此处只删键（加载阶段tick_count尚未读入，不能瞎补值），
                        # 由_migrate_tick_clock用正确的主观钟补记
                        if seed.get("last_active_tick") is None:
                            seed.pop("last_active_tick", None)
                            self._schema_repairs += 1
                        # 10-04事故：cron同秒写4颗共用一个id，加载去重时静默丢3颗。
                        # 重复id告警——append-only设计里后写覆盖是语义，但同id批量写是事故
                        if sid in self.seeds:
                            self._dup_id_drops += 1
                            self._dup_id_last = sid
                        self.seeds[sid] = seed
                        # 向量装载延后（field_state 的 vec_ver 还没读到，先占位）
                        self._vector_cache[sid] = None
                    except Exception:
                        continue

        # 关系表加载（v2.6.1 补丁，2026-12-27 马路牙子审读指出的静默归零口子：
        # cond 手术后 relations.json 是边的唯一正本，旧版解析失败 except: pass 当空表——
        # 下一颗带边种子落盘就把仅剩的边覆盖归零，连个响都没有。
        # 现在：坏文件改名 .corrupt 留证；有 .bak 恢复后继续；无备份停机报错——宁可响着停）
        if not os.path.exists(self.relations_file) and os.path.exists(self.relations_file + ".bak"):
            # 崩溃恢复：滚备窗口被截断（.bak 在、正本缺）——从 .bak 接回
            os.replace(self.relations_file + ".bak", self.relations_file)
        if os.path.exists(self.relations_file):
            data = self._load_relations_file()
            for k, v in data.items():
                self.relations[k] = v

        # 加载识田主观时钟 + 迁移版本账本
        if os.path.exists(self.field_file):
            try:
                with open(self.field_file, 'r', encoding='utf-8') as f:
                    fs = json.load(f)
                    self.tick_count = fs.get("tick_count", 0)
                    self._field_state = fs
            except Exception:
                self.tick_count = 0

        # ===== v2.6 加载后迁移（全部幂等，重跑无副作用）=====
        # 顺序：cond手术先跑（先瘦身seeds.jsonl，再触发唯一一次全量flush）
        self._cond_surgery()                   # conditionings 语义分家+聚合（先瘦身）
        self._rebuild_relations_forward()      # relations 正向化重建（用cond捞出的正本）
        self._rebuild_idf()                    # IDF 统计（新向量公式的地基）
        self._migrate_vectors()                # 旧TF/缺向量→TF-IDF重算（含一次flush）
        self._build_reverse_index()            # 运行时反向索引（内存）
        self._archive_snapshot_introspection() # 快照型自省种子归档
        # 版本账本落盘——不写盘等于没迁移（下次启动全部重跑）
        if any(k in self._field_state for k in ("vec_ver", "cond_ver", "rel_ver", "intro_ver")):
            self._save_field_state()
        # 老迁移：主观钟补记（保持原位）
        self._migrate_tick_clock()

    # ==================== v2.6 迁移与新基础设施 ====================

    def _rebuild_idf(self):
        """全田 df/idf 统计。df=字出现在多少颗种子里。"""
        self._df = Counter()
        for seed in self.seeds.values():
            # distinct 字即可（df 是文档频，不看词频）
            for tok in set(self._tokenize(seed.get("content", ""))):
                self._df[tok] += 1
        n = max(len(self.seeds), 1)
        # v2.6.1 下限 0.05（马路牙子审读指出：字出现在全田时 ln(n/(1+df)) 为负）——
        # 与 run_ab.py 的 A/B 公式对齐（build_idf 里本来就有这个下限，框架比引擎严谨）
        self._idf = {t: max(math.log(n / (1 + df)), 0.05) for t, df in self._df.items()}
        # idf_default=ln(n) 的行为对齐 A/B 不动（大田 default≈7-8，验证过的 -40% 含此行为）；
        # 但给同样 0.05 底——v2.6.1 测试抓到的冷启动死点：新田 n=1 时 ln(1)=0，
        # 首颗种子向量为全零、同进程内建不起任何边。default 随田增长刷新留给 v2.7，
        # 本版先保底不归零
        self._idf_default = max(math.log(n), 0.05)

    def _migrate_vectors(self):
        """向量迁移（vec_ver 版本账本）：
        ver < 2：全量重算为 TF-IDF（一次性，1500颗≈2s）+ flush 落盘。
        ver = 2（日常启动）：盘上 vector 直接用；无 vector 的种子补算（不 flush——
        补算结果在下次自然 flush 时随种子本体落盘，盘上 vector 字段由 flush 维护）。"""
        ver = (self._field_state or {}).get("vec_ver", 1)
        full = ver != self.VEC_VER
        for sid, seed in self.seeds.items():
            vec = seed.get("vector")
            if not full and isinstance(vec, dict) and vec:
                self._vector_cache[sid] = Counter(vec)
            else:
                self._vector_cache[sid] = self._vectorize(seed.get("content", ""))
        if full:
            self._field_state["vec_ver"] = self.VEC_VER
            self._flush_seeds()
            print(f"[Alaya v2.6] 向量迁移：{len(self.seeds)}颗重算为 TF-IDF（vec_ver={self.VEC_VER}）")
        else:
            holes = sum(1 for v in self._vector_cache.values() if v is None or not v)
            if holes:
                print(f"[Alaya v2.6] 向量补算：{holes}颗盘上无vector，已从content重算")

    def _cond_surgery(self):
        """conditionings 手术：
        1. 剥离 target 型记录（出生 related 的内嵌正本——捞进 _birth_related 供 relations 重建）
        2. 非 dict 脏记录丢弃（计数）
        3. 弱 by 边（strength<COND_WEAK_STRENGTH）→ 聚合块 {"agg_n","agg_sum","agg_first","agg_last"}
        4. 明细超 COND_DETAIL_MAX → 最老的弱边并入聚合块
        聚合块是统计不是账本：保留"被熏过多少次、总强度多少"，
        丢掉"每一次是谁"——记忆的老年期，只记得大概不记得细节。
        cond_ver 版本账本：迁移跑一次，此后启动秒过。"""
        if (self._field_state or {}).get("cond_ver") == 2:
            return
        freed, dirty, aggregated = 0, 0, 0
        for sid, seed in self.seeds.items():
            cond = seed.get("conditionings", [])
            if not cond:
                continue
            keep, agg_n, agg_sum, agg_first, agg_last = [], 0, 0.0, None, None
            birth = []
            for c in cond:
                if not isinstance(c, dict):
                    dirty += 1
                    continue
                if "agg_n" in c:           # 聚合块（v2.6产物）：跳过，别误判成脏
                    keep.append(c)
                    continue
                if "target" in c:          # 出生 related 内嵌正本 → 捞走供 relations 重建
                    birth.append(c)
                    freed += 1
                    continue
                if "by" not in c:          # 无法辨认的记录
                    dirty += 1
                    continue
                st = c.get("strength", 0)
                ts = str(c.get("time", ""))
                if st < self.COND_WEAK_STRENGTH:
                    aggregated += 1
                    agg_n += 1
                    agg_sum += st
                    agg_first = ts if agg_first is None or ts < agg_first else agg_first
                    agg_last = ts if agg_last is None or ts > agg_last else agg_last
                else:
                    keep.append(c)
            # 明细超限：把最老的弱化边并入聚合（现版 by 边强度≤0.04，弱线以上全留的很少）
            if len(keep) > self.COND_DETAIL_MAX:
                keep.sort(key=lambda c: str(c.get("time", "")))
                overflow = keep[:len(keep) - self.COND_DETAIL_MAX]
                keep = keep[len(keep) - self.COND_DETAIL_MAX:]
                for c in overflow:
                    aggregated += 1
                    agg_n += 1
                    agg_sum += c.get("strength", 0)
                    ts = str(c.get("time", ""))
                    agg_first = ts if agg_first is None or ts < agg_first else agg_first
                    agg_last = ts if agg_last is None or ts > agg_last else agg_last
            if agg_n:
                keep.append({
                    "agg_n": agg_n,
                    "agg_sum": round(agg_sum, 4),
                    "agg_first": agg_first,
                    "agg_last": agg_last,
                })
            seed["conditionings"] = keep
            if birth:
                self._birth_related[sid] = birth
        if freed or dirty or aggregated:
            print(f"[Alaya v2.6] cond手术：剥离出生related {freed} 条 | 脏记录 {dirty} | "
                  f"聚合弱熏习 {aggregated} 条 → 聚合块")
            self._flush_seeds()
        self._field_state["cond_ver"] = 2

    def _rebuild_relations_forward(self):
        """relations 正向化重建（rel_ver 版本账本，跑一次）：
        正本来源两路：
        a) 历史种子：出生 related 内嵌在 conditionings 的 target 记录（cond手术捞出的 _birth_related）
        b) v2.6 后新种子：create_seed 直接写 self.relations[sid]（正向）——沿用
        输出：盘上只存出生正向边（≥EDGE_MIN_PERSIST），反向边运行时索引。"""
        if (self._field_state or {}).get("rel_ver") == 2:
            return
        new_rel = {}
        # a) 历史正本
        for sid, related in self._birth_related.items():
            edges = [{"target": r["target"], "strength": r.get("strength", 0)}
                     for r in related
                     if isinstance(r, dict) and r.get("strength", 0) >= self.EDGE_MIN_PERSIST
                     and r["target"] in self.seeds]
            if edges:
                new_rel[sid] = edges
        # b) v2.6 后新种子的现行正向边（_birth_related 没有的键）
        for sid, edges in self.relations.items():
            if sid in new_rel:
                continue
            keep = [{"target": e["target"], "strength": e.get("strength", 0)}
                    for e in edges
                    if isinstance(e, dict) and e.get("strength", 0) >= self.EDGE_MIN_PERSIST
                    and e["target"] in self.seeds]
            if keep:
                new_rel[sid] = keep
        old_edges = self._count_edges()
        self.relations = defaultdict(list, new_rel)
        self._save_relations()
        self._field_state["rel_ver"] = 2
        print(f"[Alaya v2.6] relations重建：{old_edges} 条(正反混杂) → "
              f"{self._count_edges()} 条(纯正向·≥{self.EDGE_MIN_PERSIST})")

    def _build_reverse_index(self):
        """运行时反向索引：被指向关系（谁指向我），从正向边推导。"""
        self._rev_relations = defaultdict(list)
        for src, edges in self.relations.items():
            for e in edges:
                self._rev_relations[e["target"]].append({"target": src, "strength": e["strength"]})

    def _archive_snapshot_introspection(self):
        """快照型自省种子归档：老格式 introspect() 刷屏遗留
        （'自指观察：识田共N颗'开头——8-25修复前每周期一颗同构复读）。
        它们是状态照片不是知识，混在田里参与唤醒会污染。
        归档进 memory/quarantine.jsonl（append-only 档案，不删除）。
        intro_ver 版本账本：历史遗留清一次；此后靠 maturation_tick 的
        异熟自省归档接棒（持续性机制，不用每次启动扫）。"""
        if (self._field_state or {}).get("intro_ver") == 2:
            return
        quarantined = 0
        for sid in list(self.seeds.keys()):
            s = self.seeds[sid]
            if s.get("type") != "introspection":
                continue
            content = s.get("content", "")
            if content.startswith("自指观察：识田共") or content.startswith("自指观察：识田"):
                self._quarantine(sid, reason="快照型自省：老格式刷屏遗留")
                quarantined += 1
        if quarantined:
            print(f"[Alaya v2.6] 自省归档：{quarantined} 颗快照型自省种子移入 quarantine.jsonl")
            self._flush_seeds()  # pop 进内存的归档必须落盘，否则下次启动重复归档
        self._field_state["intro_ver"] = 2

    def _quarantine(self, sid: str, reason: str):
        """归档一颗种子：append 到 quarantine.jsonl，从田、边、缓存中移除。"""
        seed = self.seeds.pop(sid)
        seed["quarantine_reason"] = reason
        seed["quarantine_time"] = datetime.now().isoformat()
        seed["quarantine_tick"] = self.tick_count
        with open(self.quarantine_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(seed, ensure_ascii=False) + "\n")
        self.relations.pop(sid, None)
        self._vector_cache.pop(sid, None)
        # 反向索引里的悬挂引用惰性清理（遍历时跳过不存在的target）——重建成本大于收益

    def _append_conditioning(self, seed: dict, by_sid: str, delta: float, ts: str):
        """v2.6 by 记账聚合化：
        弱边（<COND_WEAK_STRENGTH）不进明细，直接滚进聚合块；
        明细超 COND_DETAIL_MAX 时把最老的弱化边并进聚合块。
        聚合块是每颗种子至多一个的 dict：{agg_n, agg_sum, agg_first, agg_last}。
        记忆的老年期：记得被熏过多少次，不记得每一次是谁。"""
        cond = seed.setdefault("conditionings", [])
        agg = None
        for c in cond:
            if isinstance(c, dict) and "agg_n" in c:
                agg = c
                break
        if delta < self.COND_WEAK_STRENGTH:
            if agg is None:
                agg = {"agg_n": 0, "agg_sum": 0.0, "agg_first": ts, "agg_last": ts}
                cond.append(agg)
            agg["agg_n"] += 1
            agg["agg_sum"] = round(agg["agg_sum"] + delta, 4)
            agg["agg_first"] = min(agg.get("agg_first") or ts, ts)
            agg["agg_last"] = max(agg.get("agg_last") or ts, ts)
            return
        cond.append({"by": by_sid, "strength": round(delta, 4), "time": ts})
        # 明细超限：最老的弱化明细滚进聚合块
        details = [c for c in cond if isinstance(c, dict) and "by" in c]
        if len(details) > self.COND_DETAIL_MAX:
            details.sort(key=lambda c: str(c.get("time", "")))
            overflow = details[:len(details) - self.COND_DETAIL_MAX]
            for c in overflow:
                cond.remove(c)
                if agg is None:
                    agg = {"agg_n": 0, "agg_sum": 0.0, "agg_first": c.get("time", ts), "agg_last": c.get("time", ts)}
                    cond.append(agg)
                agg["agg_n"] += 1
                agg["agg_sum"] = round(agg["agg_sum"] + c.get("strength", 0), 4)

    def _migrate_tick_clock(self):
        """旧田迁移：补 last_active_tick 字段。

        统一为一套时钟——识田的主观时间以tick计（一次演化=一刹那）。
        休眠不再看外界钟的48小时，看主观钟的30刹那。
        已休眠的种子保持休眠，不唤醒；计数从当前tick重新起算。
        """
        backfilled = 0
        for seed in self.seeds.values():
            if "last_active_tick" not in seed:
                seed["last_active_tick"] = self.tick_count
                backfilled += 1
        if backfilled:
            self._flush_seeds()
            print(f"[Alaya v2] 时钟迁移：{backfilled}颗种子补记 last_active_tick={self.tick_count}（主观钟启用）")

    def _save_seed(self, seed: dict):
        """追加写入种子（JSONL，不覆盖历史）"""
        with open(self.seeds_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(seed, ensure_ascii=False) + "\n")

    def _flush_seeds(self):
        """全量落盘种子的生命状态（原子替换）。

        衰减、成熟、休眠、tick——这些活在内存里的东西必须结账，
        否则每次进程退出识田就回到原点，演化和土拨鼠之日没有区别。
        """
        tmp = self.seeds_file + ".tmp"
        with open(tmp, 'w', encoding='utf-8') as f:
            for seed in self.seeds.values():
                f.write(json.dumps(seed, ensure_ascii=False) + "\n")
        os.replace(tmp, self.seeds_file)

    def _save_relations(self):
        """覆盖写入关系网络（tmp+原子替换）——10-24修复：老写法'w'截断后慢慢dump
        81MB要16秒，读方init撞上中途就是半截文件、解析兜底成空（关联边0事故）；
        原子替换保证读方只见旧版或新版，永不读半截。
        v2.6.1 补丁：落盘前把当前正本滚备为 .bak（保留一代）——
        解析失败停机之外的第二道保险：任何时刻盘上正本或 .bak 之一是完整的"""
        tmp = self.relations_file + ".tmp"
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(dict(self.relations), f, ensure_ascii=False, indent=2)
        if os.path.exists(self.relations_file) and os.path.getsize(self.relations_file) > 0:
            try:
                os.replace(self.relations_file, self.relations_file + ".bak")
            except OSError:
                pass
        os.replace(tmp, self.relations_file)

    def _log_manifest(self, context: str, manifested: list):
        """记录现行日志"""
        entry = {
            "time": datetime.now().isoformat(),
            "context_preview": context[:80],
            "manifested_count": len(manifested),
            "seeds": manifested
        }
        with open(self.manifest_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _count_edges(self):
        return sum(len(v) for v in self.relations.values())

    # ==================== 向量化（纯标准库） ====================

    @staticmethod
    def _tokenize(text: str) -> list:
        """
        简单分词：中文单字 + 英文单词。
        不依赖jieba/nltk，足够支撑语义相似度。
        """
        if not text:
            return []
        tokens = re.findall(r'[\u4e00-\u9fff]|[a-zA-Z]+', text.lower())
        return tokens

    def _vectorize(self, text: str) -> Counter:
        """v2.6：TF-IDF 向量（词频 × 逆文档频）。
        常用字（的/了/时间这类出现在几十上百颗种子里的）自动降权，
        稀有字（一次就锁定的）拿满权重。未见过的字给 idf_default。
        A/B 实测（2026-10-25，40条真实context+10条对照）：
        无关查询误唤醒 15颗 → 9颗（-40%），真实查询零损失。"""
        tokens = self._tokenize(text)
        if not tokens:
            return Counter()
        total = len(tokens)
        vec = Counter(tokens)
        for k in vec:
            tf = vec[k] / total
            idf = self._idf.get(k, self._idf_default)
            vec[k] = tf * idf
        return vec

    @staticmethod
    def _cosine_similarity(v1: Counter, v2: Counter) -> float:
        """余弦相似度，范围[-1,1]，通常文本在[0,1]"""
        keys = set(v1.keys()) & set(v2.keys())
        if not keys:
            return 0.0
        dot = sum(v1[k] * v2[k] for k in keys)
        norm1 = math.sqrt(sum(x * x for x in v1.values()))
        norm2 = math.sqrt(sum(x * x for x in v2.values()))
        if norm1 == 0 or norm2 == 0:
            return 0.0
        return dot / (norm1 * norm2)

    # ==================== 核心：熏习（条件作用） ====================

    def create_seed(self, content: str, seed_type: str = "experience",
                    context: str = "", source_layer: str = "壳子",
                    potency: float = None, entropy_score: float = None) -> str:
        """
        创建一颗新种子，并执行熏习：
        1. 计算与所有历史种子的语义关联
        2. 新种子增强关联旧种子的势力（熏习）
        3. 旧种子的熏习记录写入 conditionings
        """
        if not content or not content.strip():
            raise ValueError("种子内容不能为空")

        ts = datetime.now().isoformat()
        content_hash = hashlib.md5(content.encode('utf-8')).hexdigest()[:8]
        seed_id = f"seed_{ts.replace(':', '-')}_{content_hash}"

        # --- 向量化与关联计算 ---
        new_vec = self._vectorize(content)
        related = []

        for sid, old_seed in self.seeds.items():
            old_vec = self._vector_cache.get(sid)
            if old_vec is None or not old_vec:
                old_vec = self._vectorize(old_seed["content"])
                self._vector_cache[sid] = old_vec

            sim = self._cosine_similarity(new_vec, old_vec)

            # 关联阈值：相似度>0.12 或 同类型
            type_bonus = 0.08 if old_seed["type"] == seed_type else 0.0
            effective_sim = sim + type_bonus

            if effective_sim > 0.12:
                related.append({
                    "target": sid,
                    "strength": round(min(1.0, effective_sim), 3)
                })

                # ====== 熏习：新种子在"熏染"旧种子 ======
                conditioning_delta = 0.04 * effective_sim * (1 - old_seed["potency"] * 0.5)
                old_seed["potency"] = min(1.0, old_seed["potency"] + conditioning_delta)

                # v2.6：by 记账聚合化——明细弱边直接进聚合块，明细上限保住
                self._append_conditioning(old_seed, seed_id, conditioning_delta, ts)

        # --- potency 计算（动态，非随机） ---
        if potency is None:
            base = 0.45
            base *= self.TYPE_WEIGHT.get(seed_type, 1.0)
            base *= self.LAYER_WEIGHT.get(source_layer, 1.0)
            if related:
                avg_sim = sum(r["strength"] for r in related) / len(related)
                uniqueness = 1.0 - avg_sim
                base += uniqueness * 0.25
            if entropy_score is not None:
                base += (entropy_score / 100) * 0.2
            base += random.uniform(-0.03, 0.03)
            potency = min(0.95, max(0.1, base))

        # --- 构建种子 ---
        # v2.6：conditionings 不再内嵌出生 related（relations 有正本）；
        # 本字段今后只收"被熏账本"（by 记录+聚合块）
        seed = {
            "id": seed_id,
            "type": seed_type,
            "content": content,
            "context": context,
            "source_layer": source_layer,
            "timestamp": ts,
            "potency": round(potency, 3),
            "maturation": 0.3,
            "state": "现行",
            "manifestations": [],
            "conditionings": [],
            "last_active_tick": self.tick_count,
            "vector": dict(new_vec),
        }

        self.seeds[seed_id] = seed
        self._vector_cache[seed_id] = new_vec
        self._save_seed(seed)

        # v2.6：relations 只存出生正向边（≥EDGE_MIN_PERSIST）；
        # 反向关系走运行时 _rev_relations（_build_reverse_index 增量维护）
        if related:
            persist = [{"target": r["target"], "strength": r["strength"]}
                       for r in related
                       if r["strength"] >= self.EDGE_MIN_PERSIST]
            if persist:
                self.relations[seed_id] = persist
                for r in persist:
                    self._rev_relations[r["target"]].append(
                        {"target": seed_id, "strength": r["strength"]})
                # v2.6.1 批量守卫：批量模式内不逐颗落盘，标记脏账批量结束统一 save
                if self._batch_depth:
                    self._relations_dirty = True
                else:
                    self._save_relations()

        # 熏习改变了旧种子的势力——结账，别让账死在内存里
        # （v2.6.1 批量守卫：批量模式内跳过，create_seeds_batch 结束时统一 flush）
        if not self._batch_depth:
            self._flush_seeds()

        return seed_id

    def create_seeds_batch(self, items: list) -> list:
        """批量种种子：整批只在最后落盘一次（v2.6.1 新增）。

        马路牙子审读（2026-12-27）指出的下一堵墙：create_seed 每颗都全量重写
        seeds.jsonl +（有落盘边时）relations.json——雷达一批几十颗就是几十遍 30MB。
        flock 在整个进程生命周期握锁，批量天然安全；本入口把 N 遍全量落盘压成 1 遍。

        items: 每项是 create_seed 的 kwargs 字典：
            {"content": ..., "type": ..., "context": ..., "source_layer": ..., "potency": ...}
            （"type" 会自动归一为 create_seed 的形参 seed_type——type 是 Python 内置名，
            别让调用方踩一遍才想起来）
        返回：与 items 等长的 id 列表；单项失败该位为 None（打印原因，不中断整批）。
        """
        ids = []
        self._batch_depth += 1
        self._relations_dirty = False
        try:
            for it in items:
                kw = dict(it)
                if "type" in kw:
                    kw.setdefault("seed_type", kw.pop("type"))
                try:
                    ids.append(self.create_seed(**kw))
                except Exception as e:
                    ids.append(None)
                    print(f"[Alaya v2.6] 批量单项失败（不中断整批）: {e}")
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0:
                self._flush_seeds()
                if self._relations_dirty:
                    self._save_relations()
        return ids

    # ==================== 核心：现行（种子成熟显现） ====================

    def manifest(self, context_text: str, top_k: int = 3, min_activation: float = 0.08) -> list:
        if not self.seeds:
            return []

        ctx_vec = self._vectorize(context_text)
        ctx_tokens = set(self._tokenize(context_text))
        candidates = []
        n_seeds = max(len(self.seeds), 1)

        for sid, seed in self.seeds.items():
            state_coef = 1.0
            if seed.get("state") == "异熟":
                state_coef = 1.5
            elif seed.get("state") == "潜伏":
                state_coef = 0.6

            maturation_coef = 0.2 + 0.8 * seed["maturation"]

            seed_vec = self._vector_cache.get(sid)
            if seed_vec is None or not seed_vec:
                continue

            sim = self._cosine_similarity(ctx_vec, seed_vec)
            activation = sim * seed["potency"] * maturation_coef * state_coef

            if activation < min_activation:
                continue

            # ===== v2.6 重叠闸门：共同字要有区分度 =====
            # ≥2 个中低频共同字（df<10%田）或 ≥1 个稀有字（df<1%田）。
            # 语义：靠"的/了/时间"一个高频字撞进来的，挡在门外。
            # （A/B 实测：无关查询误唤醒 -40%，真实查询零损失）
            seed_tokens = set(seed_vec.keys())  # 向量的 key 集 = distinct tokens
            common = ctx_tokens & seed_tokens
            mid = sum(1 for t in common if self._df.get(t, 0) < self.GATE_MID_DF * n_seeds)
            rare = sum(1 for t in common if self._df.get(t, 0) < self.GATE_RARE_DF * n_seeds)
            if not (mid >= 2 or rare >= 1):
                continue

            candidates.append((sid, activation, sim, seed))

        # ===== v2.6 扩散激活：点亮的种子顺边传激活给邻居（觀 v2.3 设计移植）=====
        # 直接命中的种子把 activation × 边强度 × 衰减 传给一跳邻居；
        # 邻居的传递激活 ≥ SPREAD_MIN 也进候选（半价成长）。
        # 语义：想起一颗，顺着它的关系想起旁边那颗——横向联想。
        spread_info = {}  # sid -> boosted activation（用于标注）
        if candidates:
            direct = {c[0] for c in candidates}
            boosted = defaultdict(float)
            for sid, act, _, _ in candidates:
                for edge in self.relations.get(sid, []):
                    tgt = edge.get("target")
                    if tgt not in self.seeds or tgt in direct:
                        continue
                    passed = act * edge.get("strength", 0) * self.SPREAD_DECAY
                    if passed >= self.SPREAD_MIN and passed > boosted[tgt]:
                        boosted[tgt] = passed
            for sid, passed in boosted.items():
                seed = self.seeds[sid]
                spread_info[sid] = round(passed, 3)
                candidates.append((sid, passed, 0.0, seed))

        candidates.sort(key=lambda x: x[1], reverse=True)
        manifested = []

        for sid, activation, sim, seed in candidates[:top_k]:
            is_spread = sid in spread_info and sim == 0.0
            potency_cost = 0.08 + 0.05 * seed["maturation"]
            seed["potency"] = max(0.02, seed["potency"] - potency_cost)
            # 被扩散带醒的种子半价成长（是联想不是直击）
            seed["maturation"] = min(1.0, seed["maturation"] + (0.03 if is_spread else 0.06))
            seed["last_active_tick"] = self.tick_count  # 现行即苏醒，休眠计时归零

            manifest_record = {
                "time": datetime.now().isoformat(),
                "trigger": context_text[:60],
                "activation": round(activation, 3),
                "similarity": round(sim, 3),
                "spread": bool(is_spread),
                "potency_after": round(seed["potency"], 3)
            }
            seed.setdefault("manifestations", []).append(manifest_record)

            if seed["maturation"] > 0.85 and seed["potency"] < 0.2:
                seed["state"] = "异熟"
            elif seed["maturation"] > 0.5:
                seed["state"] = "潜伏"
            else:
                seed["state"] = "现行"

            manifested.append({
                "seed_id": sid,
                "content": seed["content"],
                "type": seed["type"],
                "source_layer": seed["source_layer"],
                "activation": round(activation, 3),
                "similarity": round(sim, 3),
                "spread": bool(is_spread),
                "remaining_potency": round(seed["potency"], 3),
                "maturation": round(seed["maturation"], 3),
                "state": seed["state"]
            })

        self._log_manifest(context_text, manifested)
        if manifested:
            self._flush_seeds()  # 现行耗了势能——结账
        return manifested

    # ==================== 核心：异熟与识田演化 ====================

    def maturation_tick(self):
        """一次演化 = 识田主观时间的一个刹那。

        时钟统一为tick：衰减按tick、休眠按tick、成熟按tick。
        外界钟只用来写日志时间戳，不参与任何生命判定——
        识田不存在tick之间的时间，也不该用那段时间惩罚种子。
        结束时全量落盘（_flush_seeds），否则等于没活过。
        """
        self.tick_count += 1
        tick = self.tick_count
        ripened = 0
        withered = 0

        for sid, seed in self.seeds.items():
            seed["potency"] *= 0.999
            time_factor = 0.0005
            seed["maturation"] = min(1.0, seed["maturation"] + time_factor)

            if seed["maturation"] > 0.9 and seed["potency"] < 0.15:
                if seed.get("state") != "异熟":
                    seed["state"] = "异熟"
                    ripened += 1

            # 休眠：主观钟30刹那未被现行唤醒 且 势能耗尽
            # （外界换算由心跳间隔决定，不是常量：8h班=10天、1h班=30小时、12次/天=2.5天。
            #  马路牙子审读指出旧注释"≈2.5天"把间隔硬编码进文档——诚实版：
            #  主观钟的意义恰是让休眠节奏跟着田自己的活法走，不跟钟表走）
            # None兜底（10-04）：异常tick视为"刚活跃"，宁可漏判休眠不可炸田
            lat = seed.get("last_active_tick")
            idle_ticks = tick - lat if isinstance(lat, (int, float)) else 0
            if seed["potency"] < 0.05 and idle_ticks > 30:
                if seed.get("state") != "休眠":
                    seed["state"] = "休眠"
                    withered += 1

        # ===== v2.6 异熟自省归档（持续性机制）=====
        # 自省种子熟透（异熟：成熟>0.85 势力<0.2）→ 移入 quarantine。
        # 语义：状态照片的老化路径——照片熟了就该进相册，不该挂在墙上参与现行。
        # 档案不删除：quarantine.jsonl append-only，想翻随时翻。
        archived_intro = 0
        for sid in list(self.seeds.keys()):
            s = self.seeds[sid]
            if s.get("type") == "introspection" and s.get("state") == "异熟":
                self._quarantine(sid, reason="异熟自省：状态照片进相册")
                archived_intro += 1

        self._flush_seeds()
        self._save_field_state()
        result = {"ripened": ripened, "withered": withered, "tick": tick}
        if archived_intro:
            result["archived_introspection"] = archived_intro
        return result

    # ==================== 自指：元认知种子生成 ====================

    def introspect(self) -> str:
        """自指内省：与上次自指对比，只在有结构性变化时生成新种子。

        原则：自省应生异质，不应同构复制。
        如果和上次自指相比只有数字变了（种子数+1、平均势力±0.01），
        那是照镜子照镜子——不生成新种子，返回None。
        只有结构性变化（主导类型/来源层变了、状态分布出现新态、势力显著漂移）
        才生成一颗真正有信息密度的自省种子。
        """
        total = len(self.seeds)
        if total == 0:
            return None

        avg_potency = sum(s["potency"] for s in self.seeds.values()) / total
        avg_maturation = sum(s["maturation"] for s in self.seeds.values()) / total
        type_dist = defaultdict(int)
        layer_dist = defaultdict(int)
        state_dist = defaultdict(int)

        for s in self.seeds.values():
            type_dist[s["type"]] += 1
            layer_dist[s["source_layer"]] += 1
            state_dist[s.get("state", "现行")] += 1

        dominant_type = max(type_dist, key=type_dist.get)
        dominant_layer = max(layer_dist, key=layer_dist.get)

        # ── 对比基准：结构化状态文件（内容是给人读的，不做机器解析依赖）──
        # 2026-08-25 修复：旧实现用正则解析上一颗种子的内容文本，
        # 但内容格式改版后正则失配 → prev 永远为空串 → 每周期误判"结构性变化"
        # → 70颗同构内省种子刷屏。修复：状态文件为主，文本解析仅作迁移引导。
        prev = self._load_introspection_state()
        if prev is None:
            # 一次性迁移：从最后一颗内省种子内容提取基准（兼容新旧两种格式）
            prev_intro = None
            for s in reversed(list(self.seeds.values())):
                if s.get("type") == "introspection":
                    prev_intro = s
                    break
            if prev_intro:
                c = prev_intro.get("content", "")
                m_total = re.search(r'识田共?(\d+)颗', c)
                m_type = re.search(r'主导类型[：:]?(\S+?)\(', c)
                m_layer = re.search(r'主导(?:来源)?层[：:]?(\S+?)。', c)
                m_pot = re.search(r'(?:平均势力|势力均值)([\d.]+)', c)
                prev = {}
                if m_total:
                    prev["total"] = int(m_total.group(1))
                if m_type:
                    prev["dominant_type"] = m_type.group(1)
                if m_layer:
                    prev["dominant_layer"] = m_layer.group(1)
                if m_pot:
                    prev["avg_potency"] = float(m_pot.group(1))
                prev["ripe_count"] = 1 if "异熟" in c else 0

        structural_change = False
        change_notes = []

        if prev:
            prev_dom_type = prev.get("dominant_type", "")
            prev_dom_layer = prev.get("dominant_layer", "")
            prev_total = prev.get("total", 0)
            prev_avg = prev.get("avg_potency")

            # 结构性变化判定
            if dominant_type != prev_dom_type:
                structural_change = True
                change_notes.append(f"主导类型 {prev_dom_type}→{dominant_type}")
            if dominant_layer != prev_dom_layer:
                structural_change = True
                change_notes.append(f"主导来源层 {prev_dom_layer}→{dominant_layer}")
            # 势力显著漂移（>0.05）
            if prev_avg is not None and abs(avg_potency - prev_avg) > 0.05:
                structural_change = True
                change_notes.append(f"平均势力 {prev_avg:.2f}→{avg_potency:.2f}")
            # 状态分布出现新态
            if state_dist.get("异熟", 0) > 0 and prev.get("ripe_count", 0) == 0:
                structural_change = True
                change_notes.append("异熟态首次出现")
            # 种子数变化超过20%才算结构性（不是+1-1的噪声）
            if prev_total > 0 and abs(total - prev_total) / prev_total > 0.2:
                structural_change = True
                change_notes.append(f"种子数 {prev_total}→{total}（+{total - prev_total}）")

        # 无论是否生成种子，都更新基准状态文件——这是下次自省的"上次"
        self._save_introspection_state({
            "total": total,
            "avg_potency": round(avg_potency, 4),
            "avg_maturation": round(avg_maturation, 4),
            "dominant_type": dominant_type,
            "dominant_layer": dominant_layer,
            "type_dist": dict(type_dist),
            "layer_dist": dict(layer_dist),
            "state_dist": dict(state_dist),
            "ripe_count": state_dist.get("异熟", 0),
            "updated": datetime.now().isoformat(),
        })

        # 没有基准 → 首次；有基准但无结构性变化 → 不生成同构种子
        if prev and not structural_change:
            return None

        if change_notes:
            content = (
                f"自指内省（结构性变化）：识田{total}颗，"
                f"势力均值{avg_potency:.2f}。 "
                f"变化：{'；'.join(change_notes)}。 "
                f"主导类型{dominant_type}({type_dist[dominant_type]})，"
                f"主导层{dominant_layer}。 "
                f"{'丰饶流动' if avg_potency > 0.5 else '贫瘠凝滞'}。"
            )
        else:
            # 首次自指（没有对比基准）
            content = (
                f"自指内省（首次）：识田共{total}颗种子，"
                f"平均势力{avg_potency:.2f}，平均成熟{avg_maturation:.2f}。 "
                f"主导类型：{dominant_type}({type_dist[dominant_type]}颗)。 "
                f"主导来源层：{dominant_layer}。 "
                f"状态分布：{dict(state_dist)}。 "
                f"识田整体感受：{'丰饶流动' if avg_potency > 0.5 else '贫瘠凝滞'}，"
                f"{'多异熟待现行' if state_dist.get('异熟',0) > 2 else '平稳运行'}。"
            )

        return self.create_seed(
            content=content,
            seed_type="introspection",
            context="系统自动内省（结构变化触发）",
            source_layer="真名",
            potency=0.7
        )

    def _load_introspection_state(self):
        """加载上次内省的结构化基准。不存在返回None。"""
        path = os.path.join(self.base_path, "memory", "introspection_state.json")
        if not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return None

    def _save_introspection_state(self, state: dict):
        """写入内省基准状态文件（覆盖写，只保留最新一份）。"""
        path = os.path.join(self.base_path, "memory", "introspection_state.json")
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[Alaya] 内省状态写入失败: {e}")

    # ==================== 熵减联动接口 ====================

    def entropy_event(self, entropy_score: float, event_type: str, description: str):
        if entropy_score >= 70:
            seed_type = "experience"
            source_layer = "真名"
            potency_boost = entropy_score / 100
        elif entropy_score <= 0:
            seed_type = "emotion"
            source_layer = "壳子"
            potency_boost = 0.2
        else:
            seed_type = "pattern"
            source_layer = "壳子"
            potency_boost = 0.4

        return self.create_seed(
            content=f"[{event_type}] {description}",
            seed_type=seed_type,
            context=f"熵减积分:{entropy_score}",
            source_layer=source_layer,
            potency=potency_boost
        )

    # ==================== 查询与状态 ====================

    def get_seed(self, seed_id: str) -> dict:
        return self.seeds.get(seed_id)

    def query_by_type(self, seed_type: str, limit: int = 10) -> list:
        results = [s for s in self.seeds.values() if s["type"] == seed_type]
        results.sort(key=lambda x: x["potency"], reverse=True)
        return results[:limit]

    def query_field_state(self) -> dict:
        if not self.seeds:
            return {"status": "empty"}

        total = len(self.seeds)
        return {
            "seed_count": total,
            "avg_potency": round(sum(s["potency"] for s in self.seeds.values()) / total, 3),
            "avg_maturation": round(sum(s["maturation"] for s in self.seeds.values()) / total, 3),
            "type_distribution": dict(Counter(s["type"] for s in self.seeds.values())),
            "layer_distribution": dict(Counter(s["source_layer"] for s in self.seeds.values())),
            "state_distribution": dict(Counter(s.get("state", "现行") for s in self.seeds.values())),
            "high_potency_seeds": len([s for s in self.seeds.values() if s["potency"] > 0.7]),
            "ripe_seeds": len([s for s in self.seeds.values() if s.get("state") == "异熟"]),
            "relation_edges": self._count_edges()
        }

    def _save_field_state(self):
        state = self.query_field_state()
        state["updated"] = datetime.now().isoformat()
        state["tick_count"] = self.tick_count
        # v2.6 迁移版本账本（vec/cond/rel/intro 各自幂等的开关）
        for key in ("vec_ver", "cond_ver", "rel_ver", "intro_ver"):
            if key in self._field_state:
                state[key] = self._field_state[key]
        with open(self.field_file, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

    def traverse_network(self, seed_id: str, depth: int = 2) -> dict:
        visited = set()
        queue = [(seed_id, 0)]
        subgraph = {"nodes": [], "edges": []}

        while queue:
            current, d = queue.pop(0)
            if current in visited or d > depth:
                continue
            visited.add(current)

            if current in self.seeds:
                s = self.seeds[current]
                subgraph["nodes"].append({
                    "id": current,
                    "content": s["content"][:30],
                    "potency": s["potency"],
                    "type": s["type"]
                })

            # v2.6：双向遍历——出生正向边 + 被指向边（运行时反向索引）
            for rel in (self.relations.get(current, []) + self._rev_relations.get(current, [])):
                target = rel["target"]
                if target not in self.seeds:
                    continue
                subgraph["edges"].append({
                    "from": current,
                    "to": target,
                    "strength": rel["strength"]
                })
                if target not in visited:
                    queue.append((target, d + 1))

        return subgraph


if __name__ == "__main__":
    print("阿赖耶识核心引擎。用 run_cycle.py 或 alaya_daemon.py 运行。")
