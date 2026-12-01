#!/usr/bin/env python3
"""运行同路回收决策包，生成可照着干的中文搬运清单（Markdown）。

用法：
    .venv/bin/python scripts/render_moving_checklist.py \
        [sample_data/moving_checklist.json] [docs/moving-checklist.md]

脚本只读取给定的工作包 JSON 并在临时 SQLite 中执行，不触碰 state/。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from liftshare.engine import LiftDesk, fixture_at, sample_actor  # noqa: E402
from liftshare.moving_plan.render import render_markdown  # noqa: E402


def main():
    package_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'sample_data' / 'moving_checklist.json'
    output_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / 'docs' / 'moving-checklist.md'

    package = fixture_at(package_path)
    with tempfile.TemporaryDirectory() as scratch:
        desk = LiftDesk(Path(scratch) / 'checklist.sqlite', lambda: package['clock'])
        desk.seed(package)
        receipt = desk.decide(package['request'], sample_actor(package))

    checklist = receipt['moving_checklist']
    markdown = render_markdown(checklist)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding='utf-8')

    print(f'checklist status: {checklist["status"]} (signable={checklist["signable"]})')
    print(f'lines: {len(checklist["lines"])}; blocked: {len(checklist["blocked_lines"])}')
    for line in checklist['lines']:
        print(f'  #{line["seq"]} {line["collect"]} {line["id"]}: {line["mode_label"]} '
              f'{line["volume_l"]}L/{line["mass_kg"]}kg/{line["work_seconds"]}s')
    for blocked in checklist['blocked_lines']:
        print(f'  BLOCKED {blocked["id"]}: {",".join(blocked["reasons"])}')
    print(f'wrote {output_path} ({len(markdown)} chars)')
    return 0 if checklist['signable'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
