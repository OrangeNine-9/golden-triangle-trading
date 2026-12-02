"""Assemble the local research workbook from frozen daily bars and the official trade sample."""
import argparse
import hashlib
import os
import tempfile
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

from openpyxl import Workbook, load_workbook

from .prepare_history import TICKS, append_ticks, download

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "resources" / "工行日线.xlsx"
WORKBOOK_NAME = "工商银行历史数据.xlsx"
SAMPLE_DIGEST = "f40380702417af066a1e1ba408413465100ceeac3f38d1d468225387585031f8"


def export_template(source):
    """Publish numeric daily bars, valuations and attribution. Fetch the exchange sample at installation."""
    out = Workbook()
    out.remove(out.active)
    with closing(load_workbook(source, read_only=True, data_only=True)) as source_book:
        for name in ("来源与处理", "历史日线", "逐笔成交样本", "估值参数"):
            tab = out.create_sheet(name)
            for row in source_book[name].values:
                if name == "来源与处理" and str(row[0]).startswith(("两源差异 ", "上版 ")):
                    continue
                tab.append(row)
                if name == "逐笔成交样本":
                    break
            tab.freeze_panes = "B2"
    out.properties.creator = "金三角交易系统"
    out.save(TEMPLATE)
    out.close()


def ensure_workbook(target, progress=print):
    if target.is_file():
        return
    progress("正在从官方来源获取工商银行逐笔样本…")
    raw = download(TICKS)
    if hashlib.sha256(raw).hexdigest() != SAMPLE_DIGEST:
        raise ValueError("官方逐笔样本校验值有变化，请核对后更新版本")
    progress("正在校验 29,633 笔成交并保存本地历史底表…")
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(load_workbook(TEMPLATE)) as workbook:
        count, *_ = append_ticks(workbook["逐笔成交样本"], raw)
        if count != 29633:
            raise ValueError("逐笔数量与发布版本不一致")
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".xlsx", delete=False) as tmp:
            temp = Path(tmp.name)
        try:
            workbook.save(temp)
            if not target.exists():
                os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


def resolve_workbook(target, *, seed=None, offline=False, progress=print):
    """Use the persistent workbook, a classroom installation, or the frozen daily bars."""
    if target.is_file():
        return target
    if seed is not None and seed.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".xlsx", delete=False) as tmp:
            temp = Path(tmp.name)
        try:
            shutil.copyfile(seed, temp)
            if not target.exists():
                os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        return target
    if not offline:
        try:
            ensure_workbook(target, progress)
            return target
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            if not TEMPLATE.is_file():
                raise
            progress(f"官方逐笔未就绪（{exc}），已启用内置日线。")
    return TEMPLATE


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-template", type=Path)
    args = parser.parse_args()
    if args.export_template:
        export_template(args.export_template)
    else:
        ensure_workbook(ROOT / "data" / WORKBOOK_NAME)
