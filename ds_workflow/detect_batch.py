#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
detect_batch.py — 批量跑法术塔检测模型（给 ds_workflow/workflow.py 调用）

必须用仓库根目录的 .venv（有 ultralytics + torch）来跑：
    .venv\\Scripts\\python.exe ds_workflow\\detect_batch.py <image_dir> <out_json> \
        --model models/spell_tower_yolo/train/weights/best.pt --conf 0.25

输出 out_json:
{
  "model": "...",
  "names": {"0": "rage_tower", ...},
  "results": {
      "001.jpg": [{"class_id": 0, "name": "rage_tower", "confidence": 0.7457}, ...],
      ...
  }
}
"""

import argparse
import json
import sys
from pathlib import Path

EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image_dir")
    ap.add_argument("out_json")
    ap.add_argument("--model", required=True)
    ap.add_argument("--conf", type=float, default=0.25)
    args = ap.parse_args()

    image_dir = Path(args.image_dir)
    files = sorted(p for p in image_dir.iterdir() if p.is_file() and p.suffix.lower() in EXTS)
    if not files:
        print(f"[detect_batch] no images in {image_dir}", file=sys.stderr)
        sys.exit(1)

    # import 在这里做：ultralytics 导入很慢（~30s）
    os_env = None
    try:
        os_env = __import__("os").environ.get("KMP_DUPLICATE_LIB_OK")
        __import__("os").environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
    except Exception:
        pass

    from ultralytics import YOLO

    model = YOLO(args.model)
    names = {int(k): v for k, v in (model.names or {}).items()}

    results = {}
    for i, f in enumerate(files, 1):
        try:
            r = model(str(f), verbose=False, conf=args.conf)[0]
            dets = []
            boxes = r.boxes
            if boxes is not None:
                for b in boxes:
                    cid = int(b.cls[0])
                    dets.append({
                        "class_id": cid,
                        "name": names.get(cid, str(cid)),
                        "confidence": round(float(b.conf[0]), 4),
                    })
            dets.sort(key=lambda d: (-d["confidence"], d["class_id"]))
            results[f.name] = dets
            print(f"[detect_batch] {i}/{len(files)} {f.name}: {len(dets)}", file=sys.stderr)
        except Exception as e:  # 单张失败也不整体挂掉
            results[f.name] = []
            print(f"[detect_batch] {f.name} ERROR: {e}", file=sys.stderr)

    out = {"model": str(args.model), "names": {str(k): v for k, v in names.items()}, "results": results}
    Path(args.out_json).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"[detect_batch] wrote {args.out_json}")


if __name__ == "__main__":
    main()
