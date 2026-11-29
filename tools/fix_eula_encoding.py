#!/usr/bin/env python
"""EULA 编码修正与约束自检。

用法：
    python tools/fix_eula_encoding.py           # 修正编码并自检
    python tools/fix_eula_encoding.py --check   # 只自检，不写盘

为什么需要：Inno Setup 的信息页按纯文本读，没有 BOM 的 UTF-8 中文会乱码，
行尾混用会让段落在大文本框里粘连。build_installer.py 不负责这些转换，
所以改完 EULA 必须跑一次。

自检项对应 docs/RELEASE.md 第 7 节列的那几条红线，能机检的都放这里。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "zh": ROOT / "installer" / "EULA.zh_CN.txt",
    "en": ROOT / "installer" / "EULA.en.txt",
}

# 与 GPL-3.0 冲突、或旧版遗留的错误表述。命中即不合格。
BANNED_ZH = {
    "同意门槛": r"请(不要|勿)安装|不同意[^\n]{0,8}(不|别)(要|必)安装|同意后方可",
    "编造法条": r"律师费",
    "权利保留": r"保留一切权利",
    "视为接受": r"视为接受",
    "本文件终止许可": r"本(协议|文件)[^\n]{0,10}终止(?!条款)",
}
BANNED_EN = {
    "acceptance gate": r"do not install|must accept (this|the) (agreement|document)",
    "invented clause": r"attorney'?s? fees",
    "rights reserved": r"All rights reserved",
    "deemed acceptance": r"deemed to (have )?accept|deemed acceptance",
    "terminates licence": r"(this|the) (agreement|document) (automatically )?terminates",
}

# 必备锚点：22 条约束里可机检的部分，靠它们落地。
REQUIRED = {
    "无需同意（GPL 第 9 条）": r"第 9\s*条|Section 9",
    "冲突以 GPL 为准": r"以 GPL-3\.0 为准|GPL-3\.0 prevails",
    "30 日纠正期": r"30 日纠正期|30-day cure period",
    "不设终止条款": r"不设终止条款|no termination clause",
    "下游不受额外限制": r"下游接收者施加任何义务|downstream",
    "民法典第五百零六条": r"第五百零六条|Article 506",
    "民法典第四百九十六条": r"第四百九十六条|Article 496",
    "民法典第四百九十七条": r"第四百九十七条|Article 497",
    "不保证模型可商用": r"可用于商业目的|commercial purposes",
    "输出不主张权利": r"对输出音轨不主张|claims no copyright or other",
    "待核实标注": r"【待核实|TO BE CONFIRMED",
    "生效日期": r"2026 年 11 月 29 日|29 November 2026",
}


def normalize(path: Path) -> bool:
    """统一成 UTF-8 BOM + CRLF。返回是否真的改过。"""
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    out = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")
    if out == raw:
        return False
    path.write_bytes(out)
    return True


def check(lang: str, path: Path) -> list[str]:
    raw = path.read_bytes()
    problems: list[str] = []

    if not raw.startswith(b"\xef\xbb\xbf"):
        problems.append("缺少 UTF-8 BOM（安装向导里中文会乱码）")
    crlf = raw.count(b"\r\n")
    lone_lf = raw.count(b"\n") - crlf
    if lone_lf:
        problems.append(f"有 {lone_lf} 处非 CRLF 行尾")

    text = raw.decode("utf-8-sig")
    banned = BANNED_ZH if lang == "zh" else BANNED_EN
    for label, pat in banned.items():
        m = re.search(pat, text, re.I)
        if m:
            line = text[: m.start()].count("\n") + 1
            problems.append(f"禁用表述「{label}」在第 {line} 行：{m.group(0)!r}")

    for label, pat in REQUIRED.items():
        if not re.search(pat, text):
            problems.append(f"缺少必备要素「{label}」")

    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查，不写盘")
    args = ap.parse_args()

    failed = False
    for lang, path in FILES.items():
        if not path.exists():
            print(f"[缺少文件] {path.relative_to(ROOT)}")
            failed = True
            continue

        if not args.check and normalize(path):
            print(f"[修正编码] {path.name} -> UTF-8 BOM + CRLF")

        problems = check(lang, path)
        if problems:
            failed = True
            print(f"[不合格] {path.name}")
            for p in problems:
                print(f"    - {p}")
        else:
            print(f"[通过] {path.name}")

    if failed:
        print("\n结论：有不合格项，见上。约束清单见 docs/RELEASE.md 第 7 节。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
