from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import os
import sys

from .domain import RouteCoordinator, InputError
from .engine import LiftDesk, fixture_at, sample_actor
from .moving_plan.render import render_markdown


SAMPLE = 'sample_data/salvage_pickups.json'
SAMPLE_CHECKLIST = 'sample_data/moving_checklist.json'


def read(path):
    if path == '-':
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding='utf-8'))


def human_demo(sample):
    actor = sample_actor(sample)
    with TemporaryDirectory() as scratch:
        runtime = LiftDesk(Path(scratch)/'demonstration.sqlite', lambda:sample['clock'])
        startup = runtime.seed(sample)
        normal = runtime.decide(sample['request'], actor)
        preflight = runtime.diagnostics(sample['request'], actor)
        update = runtime.publish(sample['incident'])
        degraded = runtime.decide(sample['request'],actor)
        restored = runtime.rollback({'expected_cursor':update['cursor'], 'effective':sample['clock'],
                                     'generation':startup['generation']})
        resumed = runtime.decide(sample['request'],actor)
        return {'normal':normal,'diagnostics':preflight,'update':update,'degraded':degraded,
                'restored':restored,'resumed':resumed}


def options():
    cli = argparse.ArgumentParser(description='旧家具循环运力匹配')
    cli.add_argument('--db', default=os.environ.get('DECISION_DB','state/decisions.sqlite'))
    cli.add_argument('--actor',default='operator',help='audit identity of the local operator')
    cli.add_argument('--role', action='append',default=[],help='repeat to supply authenticated roles')
    action = cli.add_subparsers(dest='command',required=True)
    for command in ('seed','demo'):
        action.add_parser(command).add_argument('--sample',default=SAMPLE)
    checklist = action.add_parser('checklist', help='运行搬运清单决策包并打印中文 Markdown 清单')
    checklist.add_argument('--sample', default=SAMPLE_CHECKLIST)
    for command in ('load-plan','inspect','batch','publish','rollback'):
        action.add_parser(command).add_argument('input',help='JSON file or - for standard input')
    action.add_parser('versions')
    return cli


def render_checklist_package(sample_path):
    package = fixture_at(sample_path)
    with TemporaryDirectory() as scratch:
        runtime = LiftDesk(Path(scratch) / 'checklist.sqlite', lambda: package['clock'])
        runtime.seed(package)
        receipt = runtime.decide(package['request'], sample_actor(package))
    return render_markdown(receipt['moving_checklist'])


def execute(args):
    if args.command=='demo':
        return human_demo(fixture_at(args.sample))
    if args.command == 'checklist':
        print(render_checklist_package(args.sample), end='')
        return None
    engine = LiftDesk(args.db)
    actor = RouteCoordinator(args.actor,frozenset(args.role),True)
    if args.command == 'seed':
        return engine.seed(fixture_at(args.sample))
    if args.command == 'versions':
        return engine.store.timeline()
    body = read(args.input)
    paths = {'load-plan':lambda:engine.decide(body,actor),'inspect':lambda:engine.diagnostics(body,actor),
             'batch':lambda:engine.batch(body,actor),'publish':lambda:engine.publish(body),
             'rollback':lambda:engine.rollback(body)}
    return paths[args.command]()


def main():
    try:
        result = execute(options().parse_args())
    except (InputError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({'error':str(exc)},ensure_ascii=False),file=sys.stderr)
        return 2
    if result is not None:
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
