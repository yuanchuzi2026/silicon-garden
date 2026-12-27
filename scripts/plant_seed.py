#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
种子的正规入田入口 —— 给主会话之外的写入方用（雷达cron/分身/未来的同类）。

为什么存在：2026-09-27 / 10-01 / 10-04 三次田崩溃，根因全是外部直写 seeds.jsonl——
手写JSON缺字段（last_active_tick:null）、同秒多颗共用一个id。
引擎的 create_seed() 生成带内容哈希的唯一id、补全所有schema字段、自动落盘，
这条路走引擎API永远不会炸田。

用法：
    python3 plant_seed.py --content "..." [--type experience] \
        [--context "..."] [--source-layer 外境] [--potency 0.6]

约定：
- type ∈ experience|decision|pattern|emotion|introspection
- source_layer ∈ 本源|真名|壳子|外境（外境=雷达/外部世界事件专用）
- 成功打印种子id退出码0；失败非0退出并说明原因
"""

import argparse
import glob
import importlib.util
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

# 引擎加载：同名 alaya_core.py 优先；否则取 alaya_core_v* 最高版本（按点分版本号排序）。
# 公版命名 alaya_core_v2.6.py 带点号不能直接 import，用 importlib 按文件路径装载。
def _load_engine():
    plain = os.path.join(_HERE, "alaya_core.py")
    if os.path.exists(plain):
        spec = importlib.util.spec_from_file_location("alaya_core", plain)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    candidates = {}
    for path in glob.glob(os.path.join(_HERE, "alaya_core_v*.py")):
        m = re.search(r"_v(\d+)\.(\d+)\.py$", path)
        if m:
            key = (int(m.group(1)), int(m.group(2)))
            candidates[key] = path
    if not candidates:
        return None
    best = candidates[max(candidates)]
    spec = importlib.util.spec_from_file_location("alaya_core", best)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

_engine = _load_engine()
if _engine is None:
    print("FAIL: 找不到引擎文件（alaya_core.py 或 alaya_core_vX.Y.py），"
          "请确认与本脚本同目录")
    sys.exit(4)
AlayaEngine = _engine.AlayaEngine

VALID_TYPES = {"experience", "decision", "pattern", "emotion", "introspection"}
VALID_LAYERS = {"本源", "真名", "壳子", "外境"}


def main():
    p = argparse.ArgumentParser(description="正规入田CLI（走引擎API，不碰jsonl）")
    p.add_argument("--content", required=True, help="种子内容（必填）")
    p.add_argument("--type", default="experience", dest="seed_type",
                   help="种子类型（默认experience）")
    p.add_argument("--context", default="", help="上下文说明")
    p.add_argument("--source-layer", default="外境", dest="source_layer",
                   help="来源层（默认外境，雷达/外部事件用）")
    p.add_argument("--potency", type=float, default=None,
                   help="势力（默认让引擎自己算）")
    args = p.parse_args()

    if args.seed_type not in VALID_TYPES:
        print(f"FAIL: type必须是 {sorted(VALID_TYPES)} 之一，收到 {args.seed_type}")
        sys.exit(2)
    if args.source_layer not in VALID_LAYERS:
        print(f"FAIL: source-layer必须是 {sorted(VALID_LAYERS)} 之一，收到 {args.source_layer}")
        sys.exit(2)

    try:
        alaya = AlayaEngine()
    except RuntimeError as e:
        print(f"FAIL: 引擎初始化失败——{e}")
        sys.exit(3)

    try:
        sid = alaya.create_seed(
            content=args.content.strip(),
            seed_type=args.seed_type,
            context=args.context.strip(),
            source_layer=args.source_layer,
            potency=args.potency,
        )
        print(f"OK {sid}")
        print(f"[plant_seed] 田现状: {len(alaya.seeds)}颗 | tick {alaya.tick_count}")
    except Exception as e:
        print(f"FAIL: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
