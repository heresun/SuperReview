#!/usr/bin/env python3
"""
backtest.py - BeeReview 回测脚本

在 Ground Truth 数据集上跑完整 review pipeline，对比 final.json 输出与 ground_truth，
计算 Recall / Precision / F1 / 单次成本 / 延迟 等指标。

用法:
  backtest.py --dataset <dir-or-file> [--output-dir <dir>] [--workers <list>]
  backtest.py --replay <run-dir>  # 仅基于已存在的 run 结果重新评估
"""
from __future__ import annotations
import argparse
import json
import sys
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime


BEE_ROOT = Path(__file__).resolve().parent.parent


def load_dataset(path: Path) -> list[dict]:
    cases = []
    if path.is_file():
        cases.append(json.loads(path.read_text()))
    else:
        for f in sorted(path.rglob("*.json")):
            if f.name.startswith("_"):
                continue
            try:
                data = json.loads(f.read_text())
                if "ground_truth" in data:
                    data["_source_file"] = str(f)
                    cases.append(data)
            except Exception as e:
                print(f"  [WARN] skip {f.name}: {e}", file=sys.stderr)
    return cases


def match_finding(predicted: dict, gt: dict, threshold: float = 0.5) -> bool:
    """判断预测的 finding 是否匹配某个 ground truth"""
    if predicted.get("file") != gt.get("file"):
        return False
    p_range = predicted.get("line_range", [0, 0])
    g_range = gt.get("line_range", [0, 0])
    a1, a2 = sorted(p_range)
    b1, b2 = sorted(g_range)
    overlap = max(0, min(a2, b2) - max(a1, b1) + 1)
    span = max(a2 - a1, b2 - b1, 1) + 1
    location_match = (overlap / span) >= threshold

    category_match = predicted.get("category") == gt.get("category")
    return location_match and category_match


def evaluate_run(predicted_findings: list[dict], ground_truth: list[dict]) -> dict:
    """对单个 case 评估 TP / FN / FP"""
    matched_gt = set()
    matched_pred = set()
    tp = 0

    for pi, pred in enumerate(predicted_findings):
        for gi, gt in enumerate(ground_truth):
            if gi in matched_gt:
                continue
            if match_finding(pred, gt):
                matched_gt.add(gi)
                matched_pred.add(pi)
                tp += 1
                break

    fn = len(ground_truth) - len(matched_gt)
    fp = len(predicted_findings) - len(matched_pred)

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "matched_pred_indices": sorted(matched_pred),
        "missed_gt_indices": [i for i in range(len(ground_truth)) if i not in matched_gt],
    }


def run_pipeline_for_case(case: dict, output_dir: Path) -> Path:
    """对单个 case 跑一次完整 pipeline (简化版: 只跑 dispatcher，不经过 orchestrator)"""
    run_id = f"backtest-{case['case_id']}-{datetime.utcnow().strftime('%H%M%S')}"
    run_dir = output_dir / run_id
    (run_dir / "context").mkdir(parents=True, exist_ok=True)
    (run_dir / "findings").mkdir(exist_ok=True)
    (run_dir / "report").mkdir(exist_ok=True)

    # 写入 diff + meta
    (run_dir / "context" / "diff.patch").write_text(case["diff"])
    (run_dir / "context" / "meta.json").write_text(json.dumps({
        "case_id": case["case_id"],
        "risk_level": "critical" if any(g["severity"] == "critical" for g in case["ground_truth"]) else "normal"
    }, ensure_ascii=False, indent=2))

    # 为每个 worker 生成 prompt (拼接基础 prompt + diff)
    schema = (BEE_ROOT / "prompts" / "_schema.md").read_text()
    for prompt_file in (BEE_ROOT / "prompts").glob("prompt-*.md"):
        role = prompt_file.stem.replace("prompt-", "")
        base = prompt_file.read_text()
        full = f"{base}\n\n---\n\n# 输出 Schema\n{schema}\n\n---\n\n# 本次审查的具体输入\n\n```diff\n{case['diff']}\n```\n\n**只输出 JSON, 不要任何解释。**"
        (run_dir / "context" / f"prompt-{role}.md").write_text(full)

    # 调用 dispatcher (仅外部 worker)
    subprocess.run(
        ["bash", str(BEE_ROOT / "lib" / "dispatcher.sh"), str(run_dir)],
        check=False
    )

    # 跑聚合器
    subprocess.run(
        ["python3", str(BEE_ROOT / "lib" / "aggregator.py"), str(run_dir)],
        check=False
    )

    return run_dir


def collect_predictions(run_dir: Path) -> list[dict]:
    """从 aggregated.json 提取扁平 findings 列表"""
    agg_file = run_dir / "report" / "aggregated.json"
    if not agg_file.exists():
        return []
    data = json.loads(agg_file.read_text())
    preds = []
    for bucket in ("must_fix", "should_fix", "consider"):
        preds.extend(data.get(bucket, []))
    return preds


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, help="数据集目录或单个 JSON 文件")
    parser.add_argument("--output-dir", type=Path, default=BEE_ROOT / "runs" / "backtest")
    parser.add_argument("--replay", type=Path, help="基于已存在的 run-dir 重新评估，不重新跑 pipeline")
    parser.add_argument("--skip-run", action="store_true", help="跳过 pipeline 执行，仅基于已有 findings 评估")
    args = parser.parse_args()

    if args.replay:
        cases = []
    elif args.dataset:
        cases = load_dataset(args.dataset)
    else:
        cases = load_dataset(BEE_ROOT / "dataset")

    print(f"📦 加载 {len(cases)} 个 case")
    if not cases and not args.replay:
        print("[ERROR] 没有可评估的 case", file=sys.stderr)
        sys.exit(1)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    aggregate = {"tp": 0, "fp": 0, "fn": 0}

    for case in cases:
        print(f"\n=== {case['case_id']}: {case.get('title', '')} ===")
        if args.skip_run:
            # 跳过 pipeline，仅做评估（用户需手动准备 run_dir）
            print("  ⏭ 跳过 pipeline 执行")
            continue

        run_dir = run_pipeline_for_case(case, args.output_dir)
        preds = collect_predictions(run_dir)
        metrics = evaluate_run(preds, case["ground_truth"])
        aggregate["tp"] += metrics["tp"]
        aggregate["fp"] += metrics["fp"]
        aggregate["fn"] += metrics["fn"]

        results.append({
            "case_id": case["case_id"],
            "ground_truth_count": len(case["ground_truth"]),
            "predicted_count": len(preds),
            "metrics": metrics,
            "run_dir": str(run_dir),
        })
        print(f"  → TP={metrics['tp']} FP={metrics['fp']} FN={metrics['fn']} "
              f"P={metrics['precision']} R={metrics['recall']} F1={metrics['f1']}")

    # 汇总
    if aggregate["tp"] + aggregate["fp"] > 0:
        global_p = aggregate["tp"] / (aggregate["tp"] + aggregate["fp"])
    else:
        global_p = 0
    if aggregate["tp"] + aggregate["fn"] > 0:
        global_r = aggregate["tp"] / (aggregate["tp"] + aggregate["fn"])
    else:
        global_r = 0
    global_f1 = (2 * global_p * global_r / (global_p + global_r)) if (global_p + global_r) > 0 else 0

    summary = {
        "evaluated_at": datetime.utcnow().isoformat() + "Z",
        "total_cases": len(results),
        "global_metrics": {
            "tp": aggregate["tp"], "fp": aggregate["fp"], "fn": aggregate["fn"],
            "precision": round(global_p, 3),
            "recall": round(global_r, 3),
            "f1": round(global_f1, 3),
        },
        "per_case": results,
    }
    report_file = args.output_dir / f"backtest-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.json"
    report_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n📊 全局指标: P={round(global_p,3)} R={round(global_r,3)} F1={round(global_f1,3)}")
    print(f"✅ 回测报告: {report_file}")


if __name__ == "__main__":
    main()
