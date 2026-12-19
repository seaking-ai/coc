# COC 阵型「B站视频 → 网站」全自动上站 Workflow

> 输入：一条 b站「coc星辉」视频地址。
> 输出：视频里的阵型进入 `public/data.json` + `public/images/`，`npm run deploy` 推到外部网站。

原来「半自动」靠 `auto/auto_gui.py` 点按钮 + 在网站 Admin 里手工填表；现在改成这里的一套
**命令行 workflow**，机械的步骤交给脚本，脚本对不上的地方（数量对不齐、重复版本）留下一张
`contact_sheet.jpg` 让 agent 看图判断。

---

## 0. 前置条件

| 依赖 | 位置 | 说明 |
|---|---|---|
| workflow 的 python | `auto\.venv\Scripts\python.exe` | 有 imagehash / requests / bs4 / PIL / ffmpeg-python |
| 检测的 python | `.venv\Scripts\python.exe` | 有 torch + ultralytics（只给 `detect_batch.py` 用） |
| ffmpeg | `D:\software\ffmpeg\bin\ffmpeg.exe` | ⚠️ PATH 上的 `D:\software\ffmpeg\ffmpeg.exe` 缺 DLL 跑不了；`workflow.py` 会自动挑能用的 |
| B站 cookie | 仓库根 `.env` 的 `BILIBILI_COOKIE` | 下载视频用 |
| node | `npm run deploy` | gh-pages 已装在 devDependencies |

之后所有命令都在仓库根目录执行，用 `ds_workflow\workflow.cmd`（等价于
`auto\.venv\Scripts\python.exe ds_workflow\workflow.py ...`）。

---

## 1. 常用命令

```powershell
# ⓪ 开跑前自检：环境 / 依赖 / 路径 / 数据（只读，不联网）
ds_workflow\workflow.cmd doctor

# ① 准备：下载视频+简介 → 抽帧 → 法术塔检测 → 去重 → 和简介链接对齐 → 写 review
ds_workflow\workflow.cmd prepare "https://www.bilibili.com/video/BVxxxxxxxxxx"

# ② 看 review（对齐就不用改；对不上就看 contact_sheet.jpg 改 decision.json，见 §3）
ds_workflow\workflow.cmd show <run_id>

# ③ 写入 + 发布：一条龙（apply → git add/commit/push → npm run deploy）
ds_workflow\workflow.cmd publish <run_id>

# 或者分步：
# ds_workflow\workflow.cmd apply <run_id>
# ds_workflow\workflow.cmd deploy
```

`prepare` 会在 `ds_workflow\runs\<run_id>\` 产出：

| 文件 | 内容 |
|---|---|
| `review.md` | 审阅单：候选表 + 链接表 + 是否对齐 + 下一步 |
| `contact_sheet.jpg` | 带 `#编号` 的候选缩略图拼图（agent 用 `read_image` 看这张） |
| `decision.json` | 要 apply 的配对；**自动对齐时已经填好**，对不上时自己改 |
| `candidates.json` | 机器可读：候选（id/文件/法术塔/状态/重复帧）+ links + suspect_pairs |
| `run.json` | 本次 run 的 state（stage、url、视频标题、日期前缀…） |
| `frames/` `detect_raw.json` `video.mp4` `desc.txt` | 中间产物 |

---

## 2. 流程总览

```
网址 ──[prepare]─▶ ① bilibili 下载 (video.mp4 + desc.txt)
                    ② ffmpeg fps=1/6 抽帧 → frames/ → 预处理(两侧裁20%, 见 auto_gui.py)
                    ③ detect_batch.py（根 .venv, YOLO best.pt, conf 0.25）→ 每帧类别
                    ④ 归类: tower_boxes>=2 → ok ; ==1 → failed ; ==0 → nodetect
                    ⑤ 去重: phash16 <= 12 的同一画面自动并成 1 张候选
                    ⑥ 对齐: 解析简介里 国服/国际服 链接 → parse_link_groups → links[]
                    ⑦ 写 review.md / contact_sheet.jpg / decision.json
         ──[agent 判定]─▶ 看 review.md + contact_sheet.jpg；不对齐时改 decision.json
         ──[apply]────▶ 候选图片 → 1000x1000 webp(~150KB, 复刻 server.js processImage)
                        生成 entry: id/title/image/chinaLink/internationalLink/tags/description/publishDate/createdAt
                        insert(0) 到 public/data.json（顺序与历史数据一致）
                        识别失败的图另存 ds_workflow/manual_label/
         ──[deploy]───▶ npm run deploy = vite build + gh-pages -d dist → 外部网站
```

### 数据怎么填（比手工在网站填的少了什么）

| 字段 | 来源 |
|---|---|
| `title` | `<date_prefix>.<第几张图片>`，如 `2026.8.31.7`（代表 2026年8月31日 的第 7 张图）。数量接在同日期已有标题的最大序号后面；date_prefix 来自视频发布日 `2026-06-01` → `2026.6.1` |
| `image` | `/images/layout_<ms>.webp`，由候选图 1000x1000 cover 生成 |
| `chinaLink` / `internationalLink` | 简介解析出来的同一条链接组（可能只有国服） |
| `tags` | `purpose` + `国服`/`国际服`（按链接） + `town_hall` + 法术塔类型(检测) + `decoration_phase` |
| `description` | `defaults.description` = `源自：b站coc星辉` |
| `publishDate` | 视频发布日期 `YYYY-MM-DD`（网站「按日期展示」优先用它；没有就回退用 `createdAt`） |
| `id` / `createdAt` | `uuid4` / 当前 UTC ISO 时间 |

**不用配的**：`国服/国际服` 看链接有没有；`法术塔类型` 看检测结果。
**不自动填的**：`防御武器`（第三期：火热蜡烛/英雄猎台/蛋糕投掷器）——用户说先不填（模型不认这个）。

### config.toml（默认值都在这，改值不改代码）

| key | 当前值 | 说明 |
|---|---|---|
| `defaults.town_hall` | `19本` | 大本营等级（一年一更） |
| `defaults.decoration_phase` | `第三期` | 精致台期数（约 4 个月一更） |
| `defaults.purpose` | `["冲杯"]` | 用途分类 |
| `defaults.description` | `源自：b站coc星辉` | 描述 |
| `detection.confidence` | `0.25` | YOLO 置信度阈值 |
| `detection.failed_spell_tower_count` | `1` | 只识别到 1 个法术塔 = 识别失败（2 个同类型不算失败） |
| `video.screenshot_interval` | `6` | 抽帧间隔(秒)。coc星辉视频约 **6s 一张**阵型图刚好；若 6s 数量太少（候选<链接）→ `--interval 2` 重跑 |
| `video.screenshot_start_offset` | `auto` | 起点偏移 = 间隔/2（6s→3s 起）。coc星辉每 6s 是「无陷阱版→有陷阱完整版」，从中间取才是有陷阱完整版 |
| `dedupe.near_duplicate_threshold` | `12` | phash16 距离 ≤12 → 同一画面，自动合并 |
| `dedupe.suspect_similar_threshold` | `60` | 仅「候选数 > 链接数」（2s/1s 密集抽帧）时把这类提示列进 review 供看图参考。phash 只代表**整张截图画面近似**，不是同阵型判据；6s 正常对齐不用看 |
| `manual_label.dir` | `ds_workflow/manual_label` | 识别失败的图另存这 |
| `image.*` | 1000 / 100~200KB / 150KB | 上站 webp 规格（对齐 server.js） |

---

## 3. 判定手册（脚本对不上时的处理）

`prepare` 只把机械的事做完。下面这些**看数字就能判**，不需要看图：

| 现象 | 判定 | 动作 |
|---|---|---|
| 简介里没解析到任何链接 (`link_count == 0`) | 视频简介没有阵型链接 | **结束**，向用户报告，不做任何写入 |
| 候选数 == 链接数，且没有 `nodetect` | ✅ 对齐 | 直接 `apply`（decision.json 已自动填好） |
| 候选数 == 链接数，但有 `nodetect` | ⚠️ 有 0 检出的图 | 看 contact_sheet：片尾/转场 → drop；真是阵型漏检 → 当 failed 处理（可 add） |
| 候选数 **>** 链接数 | 多了 | 看 contact_sheet → 多余的是片尾/转场，或同一阵型截了两版（含陷阱/无陷阱）→ 改 decision |
| 候选数 **<** 链接数 | 少（可能被跳过） | 用 `--interval 2` 重跑 prepare（6s 一张是刚好；2s 是补漏）；实在不行报告用户 |

**需要看图判断的（脚本做不了）**：

1. **片尾 / 转场 / 封面**（如「三连 下期见」）→ `nodetect`，看 contact_sheet 一看就知道 → `drop`。
2. **同一阵型两个版本（有陷阱 / 无陷阱）** → 只会出现在 2s/1s 密集抽帧、候选数 > 链接数时（这时 review 才会把 `suspect_pairs` 列出来供看图参考）。
   看 contact_sheet 是不是一个阵型：是 → **去重只留一张**（建议留有陷阱那版），另一张 `drop`。6s 正常对齐（候选==链接）时不需要这项。
3. **`status=failed`（只识别到 1 个法术塔）** → 识别失败，**不填法术塔类型照样加**；apply 会自动把图
   另存 `ds_workflow/manual_label/` 供之后手标注、重训模型。
4. **`status=nodetect`（0 个）** → 先看是不是阵型截图：片尾/转场就 drop；真是阵型（漏检）→ 可以 add
   （同样会进 manual_label）。

### 改 decision.json

```json
{
  "run_id": "20261218-235500_BV1HMVN6JEcr",
  "add": [ {"candidate": 1, "link": 1}, {"candidate": 2, "link": 2}, ... ],
  "drop": [18],
  "notes": "18 是片尾；5/14 同阵型只留 5"
}
```

- `candidate` = contact_sheet/review 的 `#编号`（1 开始）
- `link` = review 链接表的 `#编号`（1 开始）
- 默认配对就是「候选 i ↔ 链接 i」（时间顺序）。跳掉候选后要自己重排。
- 一个 candidate / 一个 link 只能用一次（apply 会校验，越界/重复会报错）。
- `drop` 只是给人看的备注；不写也行（不在 add 里就不会加）。
- 改完 → `ds_workflow\workflow.cmd apply <run_id>`。

---

## 4. 识别失败 → 手动标注 → 重训模型

`apply` 时凡是 `status` 为 `failed`/`nodetect` 的候选（=没填上法术塔标签的那批）会自动：

1. 复制图片到 `ds_workflow/manual_label/<title>.jpg`（title 同阵型标题，如 `2026.6.1.2.jpg`）
2. 往 `ds_workflow/manual_label/index.json` 追加一条记录（run_id、candidate、tower_boxes、原因）

之后你手动：

```powershell
python scripts\annotate_spell_towers.py ds_workflow\manual_label      # 标注界面：1/2/3 选塔，s 保存
python scripts\train_spell_tower_yolo_real.py                         # 重训（会读 models/spell_tower_annotations）
```

---

## 5. 其它命令

```powershell
ds_workflow\workflow.cmd list                 # 列出所有 run 及 stage
ds_workflow\workflow.cmd show <run_id>         # 重看 review.md
ds_workflow\workflow.cmd apply <run_id> --dry-run   # 只打印会写什么，不写盘
```

- `prepare --local-video <mp4> --local-desc <txt> --title <名字> --run-id <id>` 可以离线跑（测试用）。
- 抽帧间隔：coc星辉视频约 **6s 一张**阵型图（config 默认 `6`，原 `3` 太密会重复抽到同一张）。
  若 6s 抽出来数量明显偏少（候选 < 链接），可能是有阵型被跳过了 → `prepare --interval 2` 重跑看看。
- 抽帧偏移默认 `auto` = 间隔/2（6s → 3s 起），正好每次都取到每段的**有陷阱完整版**；若从 0s 起会全抽到无陷阱版（0 塔）。
- `prepare --interval 2` 可临时改抽帧间隔（默认读 config 的 6）。
- 简写：`apply <run_id> --pairs "2:1,4:2,..." --drop "1,3,5"` 会先替你写好 decision.json 再 apply。
- **apply 是一次性的**：成功后 `run.json.stage = applied`，重复 apply 会被拒绝。
- **apply 有防重复**：要加的链接如果已经在 `public/data.json` 里（这个视频以前加过）→ 默认中止并列出，
  确认要重复加才 `--force`。
- 一步到位：`ds_workflow\workflow.cmd publish <run_id>` = apply → git add/commit/push → `npm run deploy`
  （`publish --dry-run` 只 dry-run apply）。分步做则是 apply 后手动
  `git add public/data.json public/images && git commit -m "..." && git push`，再 `ds_workflow\workflow.cmd deploy`。
- 中途失败：删掉 `ds_workflow/runs/<run_id>` 重来（或换 `--run-id`）。
- 回滚 apply：`git checkout -- public/data.json public/images` + 删掉 run 的 manual_label 副本。

---

## 6. 目录结构

```
ds_workflow/
├── config.toml        # 默认值（大本营19本、精致台第三期…，见 §2 表）
├── workflow.py        # 主编排：doctor / prepare / show / list / apply / publish / deploy
├── detect_batch.py    # 根 .venv 跑的批量 YOLO 检测（给 workflow 的子进程）
├── workflow.cmd       # 便捷入口（自动用 auto\.venv 的 python）
├── README.md          # 本文件
├── manual_label/      # 识别失败的图 → 你手动标注后重训（apply 自动写，带 README）
└── runs/<run_id>/     # 每次 run 的产物（review.md / contact_sheet.jpg / decision.json …）
```

`runs/` 和 `manual_label/` 里的图片不进 git（见根 .gitignore）。
