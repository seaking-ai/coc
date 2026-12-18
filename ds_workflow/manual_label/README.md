# manual_label — 法术塔识别失败的待标注图片

`workflow.py apply` 时，法术塔检测 **只识别到 1 个**（或 0 个）的阵型会：

1. 图片复制到本目录：`<title>.jpg`（如 `2026.6.1.2.jpg`）
2. 往 `index.json` 追加一条记录：`run_id` / `title` / `candidate` / `tower_boxes` / `reason`

这些阵型已经按「不填法术塔类型」加进网站了。你在这里手动标注后重训模型即可：

```powershell
# 1) 标注：1=毒药塔(绿) 2=狂暴塔(红) 3=隐身塔(蓝)，点塔中心，s 保存，n 下一张，q 退出
python scripts\annotate_spell_towers.py ds_workflow\manual_label

# 2) 重训（读取 models/spell_tower_annotations 的标注）
python scripts\train_spell_tower_yolo_real.py
```

标注结果会写到 `models/spell_tower_annotations/`（annotate 脚本的固定输出）。
重训后模型的权重在 `models/spell_tower_yolo/train/weights/best.pt`。
