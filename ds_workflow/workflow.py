#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ds_workflow/workflow.py — COC 阵型「B站视频 → 网站」全自动上站流程编排

全流程（给 agent 的入口，按顺序做）：

    python ds_workflow/workflow.py doctor                  # 0) 开跑前自检（环境/依赖/路径）
    python ds_workflow/workflow.py prepare "<b站视频URL>"   # 1) 下载视频+简介 2) 抽帧 3) 检测+去重 4) 和简介链接对齐 → 写 review
    (看 runs/<run_id>/review.md；不对齐时看 contact_sheet.jpg，改 decision.json)
    python ds_workflow/workflow.py apply <run_id>          # 5) 写 public/data.json + public/images
    python ds_workflow/workflow.py publish <run_id>        # 6) apply → git add/commit/push → npm run deploy 一条龙
    python ds_workflow/workflow.py deploy                  #    （或分步：apply 后手动推 git，再 deploy）

辅助命令：
    python ds_workflow/workflow.py show <run_id>   # 打印 review 摘要
    python ds_workflow/workflow.py list            # 列出 runs
    python ds_workflow/workflow.py apply <run_id> --dry-run

抽帧间隔：coc星辉视频约 6s 一张阵型图（config.video.screenshot_interval）；
若 6s 抽出来数量明显偏少（候选 < 链接数），可能是被跳过 → 用 --interval 2 重跑。

请用 auto/.venv 的 python 跑本脚本（它有 imagehash/charset/bs4 等）：
    auto\\.venv\\Scripts\\python.exe ds_workflow\\workflow.py ...
或直接：ds_workflow\\workflow.cmd prepare "<url>"

检测模型在仓库根目录的 .venv 里跑（torch + ultralytics），由本脚本起子进程调用。
"""

import argparse
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import tomllib
except ImportError:  # python < 3.11
    import tomli as tomllib  # type: ignore


# Windows 控制台默认 GBK，打印 review.md 里的 ⚠️/❌ 会 UnicodeEncodeError；
# 统一把 stdout/stderr 切成 utf-8（不能切就忽略）。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


ROOT = Path(__file__).resolve().parent.parent
DS = Path(__file__).resolve().parent

TOWER_NAMES = {0: "狂暴塔", 1: "隐身塔", 2: "毒药塔"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tiff"}


# ------------------------------------------------------------------
# 基础工具
# ------------------------------------------------------------------
def load_config():
    with open(DS / "config.toml", "rb") as f:
        return tomllib.load(f)


def now_iso():
    """JS 的 toISOString 格式: 2026-09-03T07:42:54.385Z"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def sanitize_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", s).strip()


def date_prefix_from(pub_date: str) -> str:
    """'2026-06-01' -> '2026.6.1'（与 data.json 的 title 前缀一致）"""
    m = re.search(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})", pub_date or "")
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"{int(y)}.{int(mo)}.{int(d)}"


def date_prefix_from_title(title: str) -> str:
    """从视频标题开头抓日期: '2026.06.01_最新...' -> '2026.6.1'"""
    m = re.match(r"\s*(\d{4})[.\-_年](\d{1,2})[.\-_月](\d{1,2})", title or "")
    if m:
        y, mo, d = m.groups()
        return f"{int(y)}.{int(mo)}.{int(d)}"
    return ""


def iso_date_from_prefix(date_prefix: str) -> str:
    """'2026.8.31' -> '2026-08-31'（写入 data.json 的 publishDate 字段）"""
    m = re.match(r"\s*(\d{4})\.(\d{1,2})\.(\d{1,2})", date_prefix or "")
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"


def _read_env_cookie() -> str:
    """从仓库根 .env 里读 BILIBILI_COOKIE（不依赖 python-dotenv）。"""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return os.environ.get("BILIBILI_COOKIE", "")
    try:
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("BILIBILI_COOKIE"):
                k, _, v = line.partition("=")
                v = v.strip().strip('"').strip("'")
                if v:
                    return v
    except Exception:
        pass
    return os.environ.get("BILIBILI_COOKIE", "")


def _headers():
    return {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
        "referer": "https://www.bilibili.com/",
        "cookie": _read_env_cookie(),
    }


def find_ffmpeg() -> str:
    """
    找一个能用的 ffmpeg。
    注意：本机 PATH 上的 D:\\software\\ffmpeg\\ffmpeg.exe 少了 DLL 会 0xC0000135，
    真正能用的是 D:\\software\\ffmpeg\\bin\\ffmpeg.exe，所以这里要实测 -version。
    """
    cands = []
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)
    cands += [
        r"D:\software\ffmpeg\bin\ffmpeg.exe",
        str(ROOT / "tools" / "ffmpeg.exe"),
        str(ROOT / "ffmpeg.exe"),
    ]
    for c in cands:
        if not c or not Path(c).exists():
            continue
        try:
            r = subprocess.run([c, "-version"], capture_output=True, timeout=20)
            if r.returncode == 0:
                return c
        except Exception:
            continue
    raise RuntimeError(
        "找不到可用的 ffmpeg。请在 PATH 里放一个能跑的 ffmpeg，"
        "或改 ds_workflow/config.toml 或 workflow.find_ffmpeg() 的候选路径。"
    )


# ------------------------------------------------------------------
# Stage 1: 下载 B 站视频 + 简介（逻辑沿用 auto/auto_gui.py）
# ------------------------------------------------------------------
def download_bilibili(url: str, run_dir: Path, state: dict) -> dict:
    import requests
    from bs4 import BeautifulSoup

    headers = _headers()
    res = requests.get(url, headers=headers, timeout=30)
    res.raise_for_status()
    html = res.text

    m = re.search(r'"aid":(\d+),"bvid":"([^"]+)","cid":(\d+)', html)
    if not m:
        raise RuntimeError("无法从页面里提取 aid/bvid/cid（页面结构变了或需要登录？）")
    aid, bvid, cid = m.groups()

    soup = BeautifulSoup(html, "html.parser")
    td = soup.find("div", class_="video-info-title-inner")
    if td:
        title = td.get_text(strip=True)
    else:
        tm = re.search(r'<h1[^>]*title="([^"]+)"', html)
        title = tm.group(1) if tm else f"video_{bvid}"
    title = sanitize_name(title)

    ds = soup.find("span", class_="desc-info-text")
    desc_text = ds.get_text(strip=False) if ds else ""

    pub_date = ""
    pd = soup.find("div", class_="pubdate-ip-text")
    if pd:
        dm = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", pd.get_text(strip=True))
        if dm:
            y, mo, d = dm.groups()
            pub_date = f"{y}-{int(mo):02d}-{int(d):02d}"
    if not pub_date:
        pub_date = datetime.now().strftime("%Y-%m-%d")

    play_url = (f"https://api.bilibili.com/x/player/wbi/playurl?avid={aid}&bvid={bvid}"
                f"&cid={cid}&qn=112")
    j = requests.get(play_url, headers=headers, timeout=30).json()
    if j.get("code") != 0 or "data" not in j:
        raise RuntimeError(f"获取播放地址失败: {j.get('message')}")
    video_url = j["data"]["durl"][0]["url"]

    run_dir.mkdir(parents=True, exist_ok=True)
    vpath = run_dir / "video.mp4"
    part = vpath.with_suffix(".mp4.part")
    # B 站 CDN 偶尔会读超时；用 .part + Range 断点续传，失败保留进度，下次接着下。
    offset = part.stat().st_size if part.exists() else 0
    total = 0
    for attempt in range(1, 6):
        vheaders = dict(headers)
        if offset:
            vheaders["Range"] = f"bytes={offset}-"
        try:
            with requests.get(video_url, headers=vheaders, stream=True,
                              timeout=(15, 90)) as r:
                if offset and r.status_code == 416:
                    # Range 超出范围：说明 .part 已经完整
                    total = offset
                elif offset and r.status_code == 206:
                    cr = r.headers.get("Content-Range", "")
                    if not cr.startswith(f"bytes {offset}-"):
                        raise RuntimeError(f"断点续传范围不匹配: {cr}")
                    total = int(cr.split("/")[-1]) if "/" in cr else 0
                    print(f"[download] 断点续传: 从 {offset} 字节继续")
                    with open(part, "ab") as f:
                        for chunk in r.iter_content(65536):
                            if chunk:
                                f.write(chunk)
                                offset += len(chunk)
                else:
                    r.raise_for_status()
                    total = int(r.headers.get("Content-Length") or 0)
                    offset = 0
                    if part.exists():
                        part.unlink()
                    print("[download] 从头开始下载")
                    with open(part, "wb") as f:
                        for chunk in r.iter_content(65536):
                            if chunk:
                                f.write(chunk)
                                offset += len(chunk)
            if total and offset < total:
                raise RuntimeError(f"下载不完整: {offset}/{total}")
            shutil.move(str(part), str(vpath))
            break
        except Exception as e:
            print(f"[download] 第 {attempt}/5 次失败: {e}; 已保留 {offset} 字节断点")
            if attempt == 5:
                raise

    (run_dir / "desc.txt").write_text(desc_text, encoding="utf-8")

    state.update({
        "url": url, "aid": aid, "bvid": bvid, "cid": cid,
        "video_title": title, "pub_date": pub_date,
        "video": "video.mp4", "desc": "desc.txt",
    })
    return state


# ------------------------------------------------------------------
# Stage 2: 抽帧 + 预处理（沿用 auto_gui.py 的 preprocess）
# ------------------------------------------------------------------
def extract_frames(video_path: Path, frames_dir: Path, interval: int, cfg) -> int:
    ffmpeg = find_ffmpeg()
    # 从每段的中间开始取：coc星辉 每 6s 是「无陷阱版 → 有陷阱完整版」，从 0s 取会全抽到无陷阱版。
    off = cfg["video"].get("screenshot_start_offset", "auto")
    if isinstance(off, str) and off.strip().lower() == "auto":
        off = interval / 2
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(frames_dir / "%03d.jpg")
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", str(off),
        "-i", str(video_path),
        "-vf", f"fps=1/{interval}",
        "-qscale:v", "1", "-qmin", "1", "-qmax", "1",
        pattern,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 抽帧失败: {r.stderr[-2000:]}")

    from PIL import Image
    crop_ratio = float(cfg["video"].get("crop_ratio", 0.20))
    max_dim = int(cfg["video"].get("max_dim", 1280))

    files = sorted(frames_dir.glob("*.jpg"))
    for fp in files:
        with Image.open(fp) as im:
            if im.mode in ("RGBA", "P", "LA", "L"):
                im = im.convert("RGB")
            w, h = im.size
            c = int(w * crop_ratio)
            if w > c * 2:
                im = im.crop((c, 0, w - c, h))
            if max(im.size) > max_dim:
                im.thumbnail((max_dim, max_dim), Image.LANCZOS)
            im.save(fp, format="JPEG", quality=95, optimize=True)
    return len(files)


def run_detect(frames_dir: Path, out_json: Path, cfg):
    """起 .venv 的 python 跑 detect_batch.py（torch/ultralytics 只在根 .venv 里）。"""
    py = ROOT / cfg["detection"].get("python", ".venv/Scripts/python.exe")
    if not py.exists():
        raise RuntimeError(f"找不到检测用 python: {py}（需要 torch+ultralytics 的根 .venv）")
    model = ROOT / cfg["detection"]["model_path"]
    cmd = [str(py), str(DS / "detect_batch.py"), str(frames_dir), str(out_json),
           "--model", str(model), "--conf", str(cfg["detection"].get("confidence", 0.25))]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"检测子进程失败:\n{r.stderr[-2000:]}")

    raw = read_json(out_json)
    return raw["results"]  # {filename: [{class_id,name,confidence}, ...]}


# ------------------------------------------------------------------
# Stage 3: 检测结果归类 + 去重 + 与简介链接对齐
# ------------------------------------------------------------------
def _phash16(path: Path):
    import imagehash
    from PIL import Image
    with Image.open(path) as im:
        return imagehash.phash(im.convert("RGB"), hash_size=16)


def _townhall_tag(name: str) -> str:
    """'level18' -> '18本'"""
    m = re.match(r"level\s*(\d+)", str(name).lower())
    return f"{m.group(1)}本" if m else ""


def build_candidates(frames_dir: Path, detections: dict, cfg) -> dict:
    from PIL import Image  # noqa: F401

    files = sorted(frames_dir.glob("*.jpg"))
    names = [f.name for f in files]

    # ---- 1. 每帧的检测归类 ----
    info = {}
    for f in files:
        dets = detections.get(f.name, [])
        towers = [d for d in dets if int(d["class_id"]) in TOWER_NAMES]
        tower_types = []
        for d in towers:
            nm = TOWER_NAMES[int(d["class_id"])]
            if nm not in tower_types:
                tower_types.append(nm)
        ths = [d for d in dets if int(d["class_id"]) not in TOWER_NAMES]
        th = _townhall_tag(ths[0]["name"]) if ths else ""
        n = len(towers)
        if n >= 2:
            status = "ok"
        elif n == 1:
            status = "failed"        # 只识别到 1 个 → 识别失败（照常加，不填法术塔标签，另存 manual_label）
        else:
            status = "nodetect"      # 0 个 → 疑似非阵型图 / 漏检 → 交 agent 看
        info[f.name] = {"tower_boxes": n, "spell_towers": tower_types,
                        "townhall": th, "status": status}

    # ---- 2. 近似重复帧自动合并（同一张幻灯片停留多帧）----
    near = int(cfg.get("dedupe", {}).get("near_duplicate_threshold", 12))
    hashes = {n: _phash16(frames_dir / n) for n in names}
    parent = {n: n for n in names}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in itertools.combinations(names, 2):
        if (hashes[a] - hashes[b]) <= near:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

    groups = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    # 每组按文件名顺序取第一帧为代表
    reps = []
    for g in groups.values():
        g = sorted(g)
        reps.append((g[0], g[1:]))
    reps.sort(key=lambda t: t[0])

    # ---- 3. candidate 列表 ----
    candidates = []
    for i, (rep, dups) in enumerate(reps, 1):
        d = info[rep]
        candidates.append({
            "id": i,
            "file": f"frames/{rep}",   # 相对 run 目录
            "frame": rep,
            "duplicate_frames": dups,
            "tower_boxes": d["tower_boxes"],
            "spell_towers": d["spell_towers"],
            "townhall": d["townhall"],
            "status": d["status"],
        })

    # ---- 4. 疑似同阵型不同版本（陷阱/无陷阱等）→ 只提示，不自动合并 ----
    suspect_th = int(cfg.get("dedupe", {}).get("suspect_similar_threshold", 60))
    suspect_pairs = []
    for (c1, c2) in itertools.combinations(candidates, 2):
        d = hashes[c1["frame"]] - hashes[c2["frame"]]
        if near < d <= suspect_th:
            suspect_pairs.append({"a": c1["id"], "b": c2["id"], "diff": int(d)})
    suspect_pairs.sort(key=lambda x: x["diff"])

    return {"candidates": candidates, "suspect_pairs": suspect_pairs,
            "frame_count": len(names)}


# ---------------------------- 链接解析 ----------------------------
_LABEL_RE = re.compile(r"^(国服|国际服)\s*([0-9]*)\s*[:：]?\s*$")
_TH_RE = re.compile(r"^TH\d+\s*[:：][A-Za-z0-9_\-+/=:]+")


def _is_link(s: str) -> bool:
    s = (s or "").strip()
    return s.startswith("http") or bool(_TH_RE.match(s))


def _clean_link(s: str) -> str:
    s = (s or "").strip()
    return re.sub(r"\s*(国际服|国服)\s*$", "", s).strip()


def _link_kind(url: str) -> str:
    """'cn' | 'intl' | ''"""
    low = url.lower()
    if "link.clashofclans.com/cn" in low or "/cn?" in low:
        return "cn"
    if "link.clashofclans.com/en" in low or "/en?" in low or "/en/?" in low:
        return "intl"
    if url.strip().startswith("TH"):
        return "cn"     # TH18:WB:... 是国服短码
    return ""


def parse_link_groups(text: str):
    """
    从视频简介文字里解析 国服/国际服 链接组，按顺序返回
    [{"index": 1, "chinaLink": "...", "internationalLink": "..."}]
    支持：国服N 标签 + 下一行链接 / 国际服 标签 + 下一行链接 / 裸链接按特征判断。
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    items = []  # {"num": int|None, "cn": str|None, "intl": str|None}

    i = 0
    while i < len(lines):
        line = lines[i]
        m = _LABEL_RE.match(line)
        if m:
            kind = m.group(1)
            num = int(m.group(2)) if m.group(2) else None
            if i + 1 < len(lines) and _is_link(lines[i + 1]):
                url = _clean_link(lines[i + 1])
                i += 2
                if kind == "国服":
                    # 如果 url 行尾还带“国际服”，下一行是国际服链接
                    items.append({"num": num, "cn": url, "intl": None})
                else:
                    if items and items[-1]["intl"] is None and items[-1]["cn"]:
                        items[-1]["intl"] = url
                    else:
                        items.append({"num": num, "cn": None, "intl": url})
            else:
                i += 1
            continue

        if _is_link(line):
            url = _clean_link(line)
            k = _link_kind(url)
            if k == "intl" and items and items[-1]["intl"] is None:
                items[-1]["intl"] = url
            else:
                items.append({"num": None, "cn": url if k != "intl" else None,
                              "intl": url if k == "intl" else None})
            i += 1
            continue
        i += 1

    # 按编号排序（有编号时），并丢弃完全空的
    def sort_key(it):
        return (it["num"] if it["num"] is not None else 10 ** 6)

    if any(it["num"] is not None for it in items):
        # 稳定：有编号的按编号，无编号的按照原顺序排在其后
        indexed = sorted([it for it in items if it["num"] is not None], key=sort_key)
        unindexed = [it for it in items if it["num"] is None]
        items = indexed + unindexed

    out = []
    for j, it in enumerate(items, 1):
        if not it["cn"] and not it["intl"]:
            continue
        out.append({"index": j, "chinaLink": it["cn"] or "",
                    "internationalLink": it["intl"] or ""})
    return out


# ---------------------------- 审阅单 / decision ----------------------------
def build_review(state, cand, links, cfg):
    cs = cand["candidates"]
    n_c, n_l = len(cs), len(links)
    aligned = (n_c == n_l)
    nodetect = [c for c in cs if c["status"] == "nodetect"]
    auto_ready = aligned and not nodetect

    lines = []
    lines.append(f"# 阵型上站审阅单 · {state['run_id']}")
    lines.append("")
    lines.append(f"- 视频标题: {state.get('video_title', '')}")
    lines.append(f"- URL: {state.get('url', '')}")
    lines.append(f"- 发布日期: {state.get('pub_date', '')} → 标题前缀 `{state.get('date_prefix', '')}`")
    lines.append(f"- 抽帧: {cand.get('frame_count', 0)} 帧（每 {state.get('interval')}s），"
                 f"去重后候选: {n_c} 张（合并重复帧 {sum(len(c['duplicate_frames']) for c in cs)} 张）")
    lines.append(f"- 抽帧提示: coc星辉视频约 6s 一张阵型图最合适；若 6s 抽出来数量明显偏少"
                 f"（候选 < 链接），可能被跳过了 → 用 `--interval 2` 重跑 prepare。")
    lines.append(f"- 简介链接: {n_l} 组")
    lines.append(f"- 对齐: {'✅ 数量一致' if aligned else '❌ 数量不一致: 候选 %d vs 链接 %d' % (n_c, n_l)}")
    lines.append(f"- 自动可提交: {'是 ✅（decision.json 已自动填好）' if auto_ready else '否 ⚠️ 需要人工判断'}")
    lines.append("")
    lines.append("## 候选（按帧时间顺序）")
    lines.append("")
    lines.append("| # | 文件 | 法术塔 | 数量 | 状态 | 重复帧 |")
    lines.append("|---|---|---|---|---|---|")
    for c in cs:
        st = {"ok": "ok", "failed": "⚠ 识别失败(1个)", "nodetect": "⚠ 未检测到(0个)"}[c["status"]]
        lines.append(f"| {c['id']} | {c['frame']} | {'/'.join(c['spell_towers']) or '-'} "
                     f"| {c['tower_boxes']} | {st} | {','.join(c['duplicate_frames']) or '-'} |")
    lines.append("")
    lines.append("## 简介链接组")
    lines.append("")
    lines.append("| # | 国服链接 | 国际服链接 |")
    lines.append("|---|---|---|")
    for lk in links:
        cn = lk["chinaLink"]
        it = lk["internationalLink"]
        lines.append(f"| {lk['index']} | {cn[:70] + ('…' if len(cn) > 70 else '') if cn else '-'} "
                     f"| {it[:70] + ('…' if len(it) > 70 else '') if it else '-'} |")
    lines.append("")

    # 这条 phash 提示只在「候选比链接多」（2s/1s 密集抽帧）时才有参考意义。
    # 6s 正常流程 候选==链接 → auto_ready 直接 apply，不要被它干扰。
    if n_c > n_l and cand.get("suspect_pairs"):
        lines.append("## 疑似同阵型不同版本（仅提示，不自动合并 —— 请看图确认）")
        lines.append("")
        for p in cand["suspect_pairs"][:50]:
            lines.append(f"- 候选 {p['a']} ↔ 候选 {p['b']}  (phash 距离 {p['diff']})")
        lines.append("")

    lines.append("## 下一步")
    lines.append("")
    if auto_ready:
        lines.append("- 数量对齐，且没有 0 检测的候选 → **直接** `workflow.py apply <run_id>`。")
        lines.append("- 若打开 contact_sheet.jpg 发现有重复/非阵型，请改 decision.json 后再 apply。")
    elif n_c < n_l and links:
        # 候选不够就是抽帧漏了阵型，看图判断没有意义：直接回到抽帧改 2s 重跑。
        lines.append("- ⚠️ 候选数 < 链接数：阵型被跳过了，**不用看图**。直接回到抽帧步骤重跑：")
        lines.append("  `workflow.py prepare <url> --run-id <run_id> --interval 2`（还不够再试 1s）。")
        lines.append("- 重跑到候选数 ≥ 链接数后，再按下面的规则处理多出来的候选。")
        lines.append("- 简介里没有链接 → 流程到此为止，向用户报告「视频简介没有阵型链接」，不做任何写入。")
    else:
        lines.append("- ⚠️ 需要人工（agent）看图判断：打开 `contact_sheet.jpg`。")
        lines.append("- 编辑 `decision.json` 的 `add` 列表（每项 candidate → link 的配对），")
        lines.append("  被踢掉的候选写进 `drop` 也行（只是给人看的备注）。然后 `workflow.py apply <run_id>`。")
        lines.append("- 常见情况：候选多 → 片尾/转场图（如「三连 下期见」）或被截图两次的同阵型（含陷阱/无陷阱）→ 删掉多余；")
        lines.append("  若简介里同一链接被贴了两次，也只保留一条，drop 重复的那条 link 及其候选。")
        lines.append("- 候选 < 链接时 workflow 已自动缩小截图间隔重抽（最多两次：6s→2s→1s）；"
                     "两次后仍不够就放弃该视频，不写入。")
        lines.append("- 简介里没有链接 → 流程到此为止，向用户报告「视频简介没有阵型链接」，不做任何写入。")
    lines.append("")
    lines.append("> 状态说明: ok=≥2个法术塔(同类型2个也算正常)；failed=只识别到1个→不填法术塔标签照样加+存 manual_label；"
                 "nodetect=0个→多半是片尾/转场或漏检，交人看。")
    lines.append("")

    return "\n".join(lines), auto_ready


def make_contact_sheet(run_dir: Path, cs, out_path: Path, cols=4, thumb_w=320):
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 26)
    except Exception:
        font = ImageFont.load_default()

    tiles = []
    for c in cs:
        p = run_dir / c["file"]
        im = Image.open(p).convert("RGB")
        w, h = im.size
        th = int(h * thumb_w / w)
        im = im.resize((thumb_w, th), Image.LANCZOS)
        tiles.append((c["id"], im))

    if not tiles:
        return None
    th = max(t[1].size[1] for t in tiles) + 34
    rows = math.ceil(len(tiles) / cols)
    sheet = Image.new("RGB", (cols * thumb_w, rows * th), "white")
    d = ImageDraw.Draw(sheet)
    for i, (cid, im) in enumerate(tiles):
        r, c = divmod(i, cols)
        x, y = c * thumb_w, r * th
        sheet.paste(im, (x, y + 30))
        d.rectangle([x, y, x + thumb_w - 1, y + 30], fill="#333333")
        d.text((x + 6, y + 1), f"#{cid}", fill="yellow", font=font)
    sheet.save(out_path, quality=88)
    return out_path


# ------------------------------------------------------------------
# commands
# ------------------------------------------------------------------
def _get_run_dir(run_id):
    return DS / "runs" / run_id


def _next_run_id(url: str, title: str) -> str:
    m = re.search(r"(BV[0-9A-Za-z]+)", url or "")
    suffix = m.group(1) if m else (re.sub(r"\W+", "_", title)[:20] if title else "run")
    base = datetime.now().strftime("%Y%m%d-%H%M%S") + "_" + suffix
    rid = base
    n = 2
    while (DS / "runs" / rid).exists():
        rid = f"{base}-{n}"
        n += 1
    return rid


def cmd_prepare(args):
    cfg = load_config()
    interval = args.interval or cfg["video"].get("screenshot_interval", 6)

    if args.local_video:
        v = Path(args.local_video).resolve()
        if not v.exists():
            print(f"[prepare] 本地视频不存在: {v}")
            return 1
        title = args.title or v.stem
        run_id = args.run_id or _next_run_id("", title)
        run_dir = _get_run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        # 把本地视频拷贝/链接到 run 里
        target = run_dir / "video.mp4"
        if v.resolve() != target.resolve():
            shutil.copyfile(v, target)
        desc_text = ""
        desc_src = args.local_desc
        if desc_src and Path(desc_src).exists():
            desc_text = Path(desc_src).read_text(encoding="utf-8", errors="ignore")
        elif v.with_suffix(".txt").exists():
            desc_text = v.with_suffix(".txt").read_text(encoding="utf-8", errors="ignore")
        (run_dir / "desc.txt").write_text(desc_text, encoding="utf-8")
        pub = args.pub_date or date_prefix_from_title(title).replace(".", "-") or ""
        state = {"run_id": run_id, "url": "", "video_title": title, "pub_date": pub,
                 "video": "video.mp4", "desc": "desc.txt"}
    else:
        if not args.url:
            print("用法: workflow.py prepare <url>  或  prepare --local-video <path> --local-desc <txt>")
            return 1
        url = args.url.strip()
        # 先抓个 bvid 用于 run_id
        mb = re.search(r"(BV[0-9A-Za-z]+)", url)
        run_id = args.run_id or _next_run_id(url, "")
        run_dir = _get_run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        state = {"run_id": run_id, "url": url}
        download_bilibili(url, run_dir, state)

    state["interval"] = interval
    dp = date_prefix_from(state.get("pub_date", "")) or date_prefix_from_title(state.get("video_title", ""))
    state["date_prefix"] = dp
    state["stage"] = "downloaded"
    state["created_at"] = state.get("created_at") or now_iso()
    write_json(run_dir / "run.json", state)
    print(f"[prepare] run_id = {run_id}")
    print(f"[prepare] 视频: {state.get('video_title')}  日期: {state.get('pub_date')}  前缀: {dp}")

    # 链接先解析出来，用来决定抽帧够不够（候选 < 链接时直接缩间隔重抽，不用看图）
    desc_text = (run_dir / "desc.txt").read_text(encoding="utf-8", errors="ignore")
    links = parse_link_groups(desc_text)

    # 2) 抽帧 + 检测 + 归类；候选不够就缩小间隔重抽，最多两次（6s→2s→1s）
    cur_interval = interval
    retries = 0
    while True:
        print(f"[prepare] 抽帧中 ({cur_interval}s) ...")
        n = extract_frames(run_dir / "video.mp4", run_dir / "frames", cur_interval, cfg)
        print(f"[prepare] 抽帧完成: {n} 张")

        print("[prepare] 法术塔检测中（首次加载 YOLO 约 30s）...")
        detections = run_detect(run_dir / "frames", run_dir / "detect_raw.json", cfg)
        cand = build_candidates(run_dir / "frames", detections, cfg)

        n_c = len(cand["candidates"])
        if links and n_c < len(links):
            if retries < 2 and cur_interval > 1:
                retries += 1
                cur_interval = 2 if cur_interval >= 6 else max(1, cur_interval // 2)
                print(f"[prepare] 候选 {n_c} < 链接 {len(links)} → "
                      f"第 {retries}/2 次改用 {cur_interval}s 重抽（不用看图）")
                continue
            # 两次都还不够 → 放弃这个视频，不写任何上站产物
            state["stage"] = "abandoned"
            state["interval"] = cur_interval
            state["candidate_count"] = n_c
            state["link_count"] = len(links)
            write_json(run_dir / "run.json", state)
            print(f"[prepare] ❌ 缩间隔两次后候选仍不足（{n_c} < {len(links)}），放弃该视频。")
            return 1
        break

    state["interval"] = cur_interval
    cand["run_id"] = run_id
    cand["generated_at"] = now_iso()
    cand["links"] = links

    write_json(run_dir / "candidates.json", cand)

    review_md, auto_ready = build_review(state, cand, links, cfg)
    (run_dir / "review.md").write_text(review_md, encoding="utf-8")

    # decision.json 默认（自动可提交时填好 add；否则留空等人工）
    if auto_ready:
        add = [{"candidate": i + 1, "link": i + 1} for i in range(len(cand["candidates"]))]
        decision = {"run_id": run_id, "add": add, "drop": [], "notes": "auto: 数量对齐，按顺序配对"}
    else:
        decision = {"run_id": run_id, "add": [], "drop": [],
                    "notes": "需要人工看 contact_sheet.jpg 后填写"}
    write_json(run_dir / "decision.json", decision)

    # contact sheet
    make_contact_sheet(run_dir, cand["candidates"], run_dir / "contact_sheet.jpg")
    cand["auto_ready"] = auto_ready
    write_json(run_dir / "candidates.json", cand)

    state["stage"] = "prepared" if not auto_ready else "ready"
    state["auto_ready"] = auto_ready
    state["candidate_count"] = len(cand["candidates"])
    state["link_count"] = len(links)
    state["aligned"] = (len(cand["candidates"]) == len(links))
    write_json(run_dir / "run.json", state)

    # 产物上面已经写完了；打印只是给人看，别再因为控制台编码之类的问题把成功变成失败
    try:
        print()
        print(review_md)
        print()
        print(f"[prepare] 产物: {run_dir}")
        print("  review.md / contact_sheet.jpg / candidates.json / decision.json")
        if not links:
            print("[prepare] ⚠️ 视频简介里没有解析到阵型链接 → 按规则结束，不做任何写入。")
        elif auto_ready:
            print(f"[prepare] ✅ 自动可提交 → 下一步: workflow.py apply {run_id}")
        else:
            print(f"[prepare] ⚠️ 需要人工判断 → 看 contact_sheet.jpg，改 decision.json 后: workflow.py apply {run_id}")
    except Exception as _e:  # noqa: BLE001
        print(f"[prepare] (控制台打印失败: {_e}) 产物已写入: {run_dir}")
    return 0


def cmd_show(args):
    run_dir = _get_run_dir(args.run_id)
    p = run_dir / "review.md"
    if not p.exists():
        print(f"找不到 {p}")
        return 1
    print(p.read_text(encoding="utf-8"))
    return 0


def cmd_list(args):
    base = DS / "runs"
    if not base.exists():
        print("(no runs)")
        return 0
    for d in sorted(base.iterdir()):
        rj = d / "run.json"
        if rj.exists():
            s = read_json(rj)
            print(f"{d.name}  stage={s.get('stage')}  auto_ready={s.get('auto_ready')}  "
                  f"视频={s.get('video_title','')}")
    return 0


def cmd_doctor(args):
    """开跑前自检：环境 / 依赖 / 路径 / 数据。只读，不联网不写文件。"""
    import importlib.util

    ok = True

    def check(cond, name, detail=""):
        nonlocal ok
        if not cond:
            ok = False
        print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    print("== ds_workflow doctor ==")
    print(f"python {sys.version.split()[0]}  ({sys.executable})  stdout={getattr(sys.stdout, 'encoding', None)}")

    for mod in ("requests", "bs4", "PIL", "imagehash", "chardet"):
        check(importlib.util.find_spec(mod) is not None, f"模块 {mod}")

    try:
        check(True, "ffmpeg", find_ffmpeg())
    except Exception as e:  # noqa: BLE001
        check(False, "ffmpeg", str(e))

    try:
        cfg = load_config()
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] 读 config.toml — {e}")
        return 1

    py = ROOT / cfg["detection"].get("python", ".venv/Scripts/python.exe")
    check(py.exists(), "检测 python", str(py))
    model = ROOT / cfg["detection"]["model_path"]
    check(model.exists(), "检测模型", str(model))
    if py.exists():
        try:
            r = subprocess.run([str(py), "-c", "import torch, ultralytics"],
                               capture_output=True, timeout=120)
            check(r.returncode == 0, "检测 python 可 import torch/ultralytics",
                  "" if r.returncode == 0 else r.stderr.decode(errors="ignore")[-200:])
        except Exception as e:  # noqa: BLE001
            check(False, "检测 python 可 import torch/ultralytics", str(e))

    check(bool(_read_env_cookie()), "BILIBILI_COOKIE")
    check(shutil.which("npm") is not None, "npm", shutil.which("npm") or "")
    check(shutil.which("node") is not None, "node", shutil.which("node") or "")

    data_path = ROOT / cfg["paths"]["data_json"]
    if data_path.exists():
        try:
            data = read_json(data_path)
            check(True, "public/data.json", f"{len(data)} 条")
        except Exception as e:  # noqa: BLE001
            check(False, "public/data.json", str(e))
    else:
        check(False, "public/data.json", str(data_path))

    interval = cfg["video"].get("screenshot_interval")
    check(interval is not None and int(interval) > 0, "video.screenshot_interval",
          f"{interval}（coc星辉 6s 一张刚好；start_offset={cfg['video'].get('screenshot_start_offset')}）")

    if (ROOT / "dist").exists():
        files = [p for p in (ROOT / "dist").rglob("*") if p.is_file()]
        print(f"[INFO] dist {len(files)} 个文件；deploy 已用 gh-pages --remove \"{{assets/*,index/*}}\" 避开 ENAMETOOLONG")

    print("doctor: " + ("全部通过 ✅" if ok else "有 FAIL，见上 ⚠️"))
    return 0 if ok else 1


# ---------------------------- apply ----------------------------
def _site_image(src: Path, dst: Path, cfg):
    """复刻 server.js processImage: 1000x1000 cover webp，~150KB (100-200KB)。"""
    from PIL import Image
    import io

    size = int(cfg["image"].get("size", 1000))
    MIN = int(cfg["image"].get("min_bytes", 102400))
    MAX = int(cfg["image"].get("max_bytes", 204800))

    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        scale = max(size / w, size / h)
        nw, nh = max(size, round(w * scale)), max(size, round(h * scale))
        im = im.resize((nw, nh), Image.LANCZOS)
        left = (nw - size) // 2
        top = (nh - size) // 2
        im = im.crop((left, top, left + size, top + size))

        def enc(q):
            b = io.BytesIO()
            im.save(b, format="WEBP", quality=int(q))
            return b.getvalue()

        lo, hi, q = 10, 100, 80
        data = enc(q)
        for _ in range(12):
            sz = len(data)
            if sz > MAX:
                hi = q - 1
            elif sz < MIN:
                lo = q + 1
            else:
                break
            if lo > hi:
                break
            q = max(lo, min(hi, (lo + hi) // 2))
            data = enc(q)
    dst.write_bytes(data)
    return len(data)


def _build_tags(cand, link, cfg):
    d = cfg["defaults"]
    tags = []
    tags.extend(d.get("purpose", []))
    if link.get("chinaLink"):
        tags.append("国服")
    if link.get("internationalLink"):
        tags.append("国际服")
    if d.get("town_hall"):
        tags.append(d["town_hall"])
    if cand.get("status") == "ok":
        for t in cand.get("spell_towers", []):
            if t not in tags:
                tags.append(t)
    if d.get("decoration_phase"):
        tags.append(d["decoration_phase"])
    # 去重但保持顺序
    seen = set()
    out = []
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _parse_pairs(text: str):
    """'2:1,4:2' → [{'candidate': 2, 'link': 1}, ...]（decision.json add 的简写）"""
    out = []
    for part in re.split(r"[,\s]+", (text or "").strip()):
        if not part:
            continue
        m = re.match(r"^(\d+)\s*[:=\-→>]+\s*(\d+)$", part)
        if not m:
            raise ValueError(f"无法解析 {part!r}（格式 candidate:link，如 2:1）")
        out.append({"candidate": int(m.group(1)), "link": int(m.group(2))})
    return out


def _parse_drop(text: str):
    """'1,3,5' → [1, 3, 5]"""
    return [int(x) for x in re.split(r"[,\s]+", (text or "").strip()) if x]


def cmd_apply(args):
    cfg = load_config()
    run_dir = _get_run_dir(args.run_id)
    st_path = run_dir / "run.json"
    if not st_path.exists():
        print(f"找不到 run: {args.run_id}")
        return 1
    state = read_json(st_path)
    if state.get("stage") == "applied":
        print("该 run 已经 apply 过了，不重复添加。")
        return 1

    cand_doc = read_json(run_dir / "candidates.json")
    cands = cand_doc["candidates"]
    links = cand_doc["links"]
    dec = read_json(run_dir / "decision.json")

    # decision.json 的简写：--pairs "2:1,4:2,..." / --drop "1,3,5"
    if getattr(args, "pairs", None) or getattr(args, "drop", None):
        try:
            if getattr(args, "pairs", None):
                dec["add"] = _parse_pairs(args.pairs)
                dec["notes"] = f"pairs: {args.pairs}"
            if getattr(args, "drop", None):
                dec["drop"] = _parse_drop(args.drop)
            dec.setdefault("run_id", args.run_id)
            write_json(run_dir / "decision.json", dec)
        except ValueError as e:
            print(f"--pairs/--drop 解析失败: {e}")
            return 1

    adds = dec.get("add", [])
    if not adds:
        print("decision.json 的 add 为空：请先看 review.md / contact_sheet.jpg 并填好 add 列表。")
        return 1

    # 校验
    seen_c, seen_l = set(), set()
    for a in adds:
        ci, li = int(a["candidate"]), int(a["link"])
        if not (1 <= ci <= len(cands)):
            print(f"candidate 越界: {ci}")
            return 1
        if not (1 <= li <= len(links)):
            print(f"link 越界: {li}")
            return 1
        if ci in seen_c or li in seen_l:
            print(f"重复配对: candidate {ci} / link {li}")
            return 1
        if not (links[li - 1].get("chinaLink") or links[li - 1].get("internationalLink")):
            print(f"link #{li} 没有链接")
            return 1
        seen_c.add(ci)
        seen_l.add(li)

    data_path = ROOT / cfg["paths"]["data_json"]
    images_dir = ROOT / cfg["paths"]["images_dir"]
    data = read_json(data_path)
    before = len(data)

    # 防重复：要加的链接如果已经在 data.json 里 → 默认拒绝（可能这个视频早就加过了）
    existing = {}
    for x in data:
        for k in ("chinaLink", "internationalLink"):
            v = (x.get(k) or "").strip()
            if v:
                existing.setdefault(v, x.get("title", ""))
    conflicts = []
    seen_in_run = {}
    for a in adds:
        lk = links[int(a["link"]) - 1]
        for v in (lk.get("chinaLink"), lk.get("internationalLink")):
            if not v:
                continue
            if v in existing:
                conflicts.append((int(a["link"]), existing[v], v[:60]))
            # 同一次 prepare 里简介把同一链接贴了两次：也视为冲突，只保留一条
            if v in seen_in_run and seen_in_run[v] != int(a["link"]):
                conflicts.append((int(a["link"]), f"本 run link #{seen_in_run[v]}（重复贴链）", v[:60]))
            seen_in_run.setdefault(v, int(a["link"]))
    if conflicts and not getattr(args, "force", False):
        print(f"⚠️ 有 {len(conflicts)} 条链接已经在 data.json 里（疑似重复添加），已中止。")
        for li, t, v in conflicts[:10]:
            print(f"   link #{li} 已存在 title={t}: {v}")
        print("   确认要重复加 → 加 --force；否则请 drop 这些 link。")
        return 1

    base_ms = int(time.time() * 1000)
    new_entries = []
    manual_dir = ROOT / cfg["manual_label"]["dir"]
    manual_records = []

    # 标题 = <日期>.<当天第几张图片>：编号接在同日期已有标题的最大序号后面
    #   例：data.json 里已有 2026.8.31.1 ~ 2026.8.31.7 → 这次的第一张就是 2026.8.31.8
    used_nums = []
    for x in data:
        t = str(x.get("title") or "")
        if t.startswith(state["date_prefix"] + "."):
            suffix = t[len(state["date_prefix"]) + 1:]
            if suffix.isdigit():
                used_nums.append(int(suffix))
    next_no = (max(used_nums) if used_nums else 0) + 1
    publish_date = iso_date_from_prefix(state.get("date_prefix", "")) or (state.get("pub_date") or "")

    for k, a in enumerate(adds):
        c = cands[int(a["candidate"]) - 1]
        lk = links[int(a["link"]) - 1]
        title = f"{state['date_prefix']}.{next_no + k}"

        # 1. 生成站用 webp
        src = run_dir / c["file"]
        img_name = f"layout_{base_ms + k * 311}.webp"
        while (images_dir / img_name).exists():
            img_name = f"layout_{base_ms + k * 311 + 1}.webp"
        if not args.dry_run:
            size_b = _site_image(src, images_dir / img_name, cfg)
        else:
            size_b = 0

        tags = _build_tags(c, lk, cfg)
        entry = {
            "id": str(uuid.uuid4()),
            "title": title,
            "image": f"/images/{img_name}",
            "chinaLink": lk.get("chinaLink", ""),
            "internationalLink": lk.get("internationalLink", ""),
            "tags": tags,
            "description": cfg["defaults"].get("description", ""),
            "createdAt": now_iso(),
        }
        if publish_date:
            entry["publishDate"] = publish_date   # 视频发布日期（「按日期展示」优先用它）
        new_entries.append(entry)

        # 2. 识别失败(或 0 检出的) → 另存 manual_label 供人工标注重训
        if c.get("status") in ("failed", "nodetect"):
            manual_dir.mkdir(parents=True, exist_ok=True)
            mf = manual_dir / f"{title}.jpg"
            if not args.dry_run:
                shutil.copyfile(src, mf)
            manual_records.append({
                "file": mf.name, "title": title, "run_id": state["run_id"],
                "candidate": c["id"], "tower_boxes": c["tower_boxes"],
                "status": c["status"], "spell_towers": c.get("spell_towers", []),
                "reason": "识别失败(只识别到1个法术塔)" if c["status"] == "failed" else "未检测到法术塔",
            })

    if not args.dry_run:
        # 模仿 server.js：逐个 unshift，所以最后一条在数组最前面
        for e in new_entries:
            data.insert(0, e)
        data_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        # manual_label 索引
        if manual_records:
            idx_p = manual_dir / "index.json"
            old = []
            if idx_p.exists():
                try:
                    old = read_json(idx_p)
                except Exception:
                    old = []
            old.extend(manual_records)
            write_json(idx_p, old)

        state["stage"] = "applied"
        state["applied"] = [e["title"] for e in new_entries]
        state["applied_at"] = now_iso()
        write_json(st_path, state)

    print(f"[apply] {'(dry-run) ' if args.dry_run else ''}新增 {len(new_entries)} 条 "
          f"(data.json: {before} -> {before + len(new_entries)})")
    for e in new_entries[:5]:
        print("  ", e["title"], e["image"], e["tags"])
    if len(new_entries) > 5:
        print(f"  ... 共 {len(new_entries)} 条")
    if manual_records:
        print(f"[apply] 识别失败 {len(manual_records)} 张已另存: {cfg['manual_label']['dir']}")
        for r in manual_records[:10]:
            print("   ", r["file"], r["reason"])
    if not args.dry_run:
        print("[apply] 下一步: workflow.py deploy  (= npm run deploy)")
    return 0


# ---------------------------- deploy ----------------------------
def cmd_deploy(args):
    cfg = load_config()
    cmd = cfg["deploy"].get("command", "npm run deploy")
    print(f"[deploy] {cmd}  (cwd={ROOT})")
    r = subprocess.run(cmd, cwd=str(ROOT), shell=True)
    return r.returncode


def cmd_publish(args):
    """apply → git add/commit/push → npm run deploy 一条龙。"""
    if getattr(args, "dry_run", False):
        return cmd_apply(args)

    rc = cmd_apply(args)
    if rc != 0:
        return rc

    state = read_json(_get_run_dir(args.run_id) / "run.json")
    applied = state.get("applied", [])

    def git(args_list):
        print("[publish] git " + " ".join(args_list))
        return subprocess.run(["git"] + args_list, cwd=str(ROOT)).returncode

    if git(["add", "--", "public/data.json", "public/images"]) != 0:
        print("[publish] git add 失败")
        return 1

    staged = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(ROOT)).returncode
    if staged == 1:  # 有暂存改动 → commit
        msg = getattr(args, "message", None) or f"添加 {state.get('date_prefix', '')} 的 {len(applied)} 个阵型"
        if git(["commit", "-m", msg]) != 0:
            print("[publish] git commit 失败")
            return 1
    elif staged == 0:
        print("[publish] git 没有可提交的改动")
    else:
        print("[publish] git diff --cached 失败")
        return 1

    branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                                     cwd=str(ROOT), text=True).strip()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"],
                                   cwd=str(ROOT), text=True).strip()
    for attempt in range(1, 4):
        if git(["push", "origin", branch]) == 0:
            break
        print(f"[publish] git push 第 {attempt}/3 次失败")
        # GitHub 偶发 504：命中时 commit 其实可能已经到远端，先核对再重试
        remote = subprocess.run(
            ["git", "ls-remote", "origin", f"refs/heads/{branch}"],
            cwd=str(ROOT), capture_output=True, text=True).stdout.split()
        if remote and remote[0] == head:
            print("[publish] 远端已有该 commit，跳过重推")
            break
        if attempt == 3:
            print("[publish] git push 失败")
            return 1
        import time
        time.sleep(5)

    return cmd_deploy(args)


# ------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="COC 阵型自动上站 workflow")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prepare", help="下载视频+简介 → 抽帧 → 检测 → 对齐 → 写 review")
    p.add_argument("url", nargs="?")
    p.add_argument("--local-video")
    p.add_argument("--local-desc")
    p.add_argument("--title")
    p.add_argument("--pub-date")
    p.add_argument("--run-id")
    p.add_argument("--interval", type=int)
    p.set_defaults(func=cmd_prepare)

    p = sub.add_parser("show"); p.add_argument("run_id"); p.set_defaults(func=cmd_show)
    p = sub.add_parser("list"); p.set_defaults(func=cmd_list)
    p = sub.add_parser("doctor", help="开跑前自检：环境 / 依赖 / 路径 / 数据")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("apply", help="按 decision.json 写入 public/data.json + public/images")
    p.add_argument("run_id"); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true", help="忽略链接已存在的重复检查")
    p.add_argument("--pairs", help='add 的简写: "2:1,4:2"（candidate:link）')
    p.add_argument("--drop", help='drop 的简写: "1,3,5"')
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("publish", help="apply → git add/commit/push → npm run deploy 一条龙")
    p.add_argument("run_id"); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--pairs", help='add 的简写: "2:1,4:2"（candidate:link）')
    p.add_argument("--drop", help='drop 的简写: "1,3,5"')
    p.add_argument("--message", help="git commit message（默认自动）")
    p.set_defaults(func=cmd_publish)

    p = sub.add_parser("deploy", help="npm run deploy"); p.set_defaults(func=cmd_deploy)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main() or 0)
