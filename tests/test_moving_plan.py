"""M7 moving_plan：整搬/拆运裁决与搬运清单契约测试。

覆盖任务书的每条硬规则：
* 系统在两种搬法都赶得上时段时定案（拆运换容量增益，否则整搬省工时）；
* 拆运必须有住户同意，无同意不派拆工、不生成拆卸工序；
* 拆运部件整套过电梯、整套装同一辆车，容量不足拒绝该搬法；
* 拆装加搬运超出预约上门时段，该搬法不能签发；
* 端到端 /load-plan 回执携带 moving_checklist，且既有链路不回归。
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from liftshare.domain import (RouteCoordinator, CollectionEdition, SalvageSnapshot,
                              CollectionItem, FeasibleCollections, CollectionCandidate,
                              LiftOrder)
from liftshare.engine import LiftDesk, fixture_at, sample_actor
from liftshare.route_diversity.contracts import Selection
from liftshare.moving_plan import build_moving_checklist
from liftshare.moving_plan.render import render_markdown
from liftshare.moving_plan.contracts import (
    MODE_WHOLE, MODE_DISASSEMBLED, SIGN_READY, SIGN_MANUAL,
    CONSENT_REQUIRED, ELEVATOR_PART, ELEVATOR_WHOLE, CAPACITY, TIME_EXCEEDED,
    RATIONALE_KNOCK_CAPACITY_GAIN, RATIONALE_WHOLE_PREFERRED,
    RATIONALE_KNOCK_OVERLOAD_RESCUE,
)
from tests.runtime_data import CaseData

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'sample_data' / 'moving_checklist.json'


def make_record(key, label=None, group='storage', meta=None):
    raw = {
        'id': key, 'label': label or key, 'group': group, 'text': label or key,
        'tags': ['wood'], 'roles': [], 'begin': 0, 'until': 10**9, 'updated': 0,
        'meta': meta if meta is not None else {},
    }
    return CollectionItem.parse(raw)


def cabinet_meta(**overrides):
    meta = {
        'capacity': 1, 'reserved': 0, 'handles': ['blanket'], 'collection_code': 'W27',
        'zone': 'inner-west', 'volume_l': 900, 'mass_kg': 80,
        'lift_width_cm': 100, 'short_side_cm': 95,
        'disassembly': {
            'kind': 'cabinet', 'consent_required': True,
            'take_down_seconds': 600, 'assemble_seconds': 0, 'carry_seconds': 300,
            'whole_carry_seconds': 300,
            'parts': [
                {'name': '柜门', 'quantity': 2, 'volume_l': 70, 'mass_kg': 16, 'pass_cm': 80},
                {'name': '侧板', 'quantity': 2, 'volume_l': 45, 'mass_kg': 14, 'pass_cm': 82},
                {'name': '层板', 'quantity': 3, 'volume_l': 22, 'mass_kg': 6, 'pass_cm': 70},
                {'name': '五金袋', 'quantity': 1, 'volume_l': 4, 'mass_kg': 2, 'pass_cm': 10},
            ],
        },
    }
    meta.update(overrides)
    return meta


def simple_meta(code, volume, mass, lift=110, side=70):
    return {'capacity': 2, 'reserved': 0, 'handles': ['blanket'], 'collection_code': code,
            'zone': 'inner-west', 'volume_l': volume, 'mass_kg': mass,
            'lift_width_cm': lift, 'short_side_cm': side}


def make_query(context=None, at=0):
    requirements = {'window': [0, 5000], 'zone': 'inner-west', 'required': ['blanket'],
                    'vehicle_volume': 1200, 'vehicle_mass': 200, 'door_width_cm': 100}
    if context:
        requirements.update(context)
    return LiftOrder(RouteCoordinator('tester', frozenset(['logistics']), True),
                     'solid wood', ('solid', 'wood'), at, 10, requirements, (), '', 0)


def make_frame(config=None, holds=None):
    data = {'config': config or {}, 'holds': holds or []}
    edition = CollectionEdition(1, 1, 'test-digest')
    return SalvageSnapshot(edition, data)


def candidate(record, score=1.0):
    return CollectionCandidate(record, score, ('overlap-window',), {})


def plan(records, selected, offers, context=None, config=None, frame=None):
    query = make_query(context)
    frame = frame or make_frame(config)
    source = FeasibleCollections(frame.pickup_revision, tuple(records))
    selection = Selection(tuple(candidate(r) for r in selected), {}, '')
    offer_entries = tuple(candidate(r, score=2.0 - index) for index, r in enumerate(offers))
    return build_moving_checklist(query, selection, offer_entries, source, frame)


def line_by_id(checklist, key):
    return next(line for line in checklist['lines'] if line['id'] == key)


def blocked_by_id(checklist, key):
    return next(line for line in checklist['blocked_lines'] if line['id'] == key)


class TestMovingPlanRules(unittest.TestCase):
    def test_knock_frees_capacity_and_system_picks_disassembly(self):
        cabinet = make_record('cab1', 'Big wardrobe', meta=cabinet_meta())
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 400, 30))
        small = make_record('small1', 'Wood crate', group='storage', meta=simple_meta('G11', 200, 10, 90, 40))
        checklist = plan([cabinet, bench, small], selected=[cabinet, bench], offers=[cabinet, bench, small],
                         context={'resident_consent': True})
        self.assertEqual(checklist['status'], SIGN_READY)
        self.assertTrue(checklist['signable'])
        cab = line_by_id(checklist, 'cab1')
        self.assertEqual(cab['mode'], MODE_DISASSEMBLED)
        self.assertEqual(cab['mode_label'], '拆运')
        self.assertEqual(cab['part_count'], 8)  # 2+2+3+1
        self.assertTrue(all(p['elevator_fit'] and p['vehicle_door_fit'] for p in cab['parts']))
        self.assertTrue(cab['consent']['granted'])
        extra = line_by_id(checklist, 'small1')
        self.assertEqual(extra['mode'], MODE_WHOLE)
        self.assertEqual(extra['origin'], 'extra-small-item')
        choice = checklist['system_decision']['cabinet_choices'][0]
        self.assertEqual(choice['decision'], MODE_DISASSEMBLED)
        self.assertEqual(choice['rationale'], RATIONALE_KNOCK_CAPACITY_GAIN)
        totals = checklist['system_decision']['final_totals']
        self.assertEqual(totals['volume_l'], 300 + 400 + 200)
        self.assertEqual(totals['mass_kg'], 80 + 30 + 10)
        self.assertEqual(totals['extra_small_items'], ['small1'])
        # 中文工单可照做：拆运工序与部件表都在回执里。
        rendered = render_markdown(checklist)
        self.assertIn('拆运件作业卡', rendered)
        self.assertIn('柜门×2', rendered)
        self.assertIn('整套过电梯', rendered)

    def test_without_consent_no_disassembly_is_dispatched(self):
        cabinet = make_record('cab1', 'Big wardrobe', meta=cabinet_meta())
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 400, 30))
        # 整车容量足够整搬：无同意时系统只能定整搬，且不产出任何拆卸工序。
        checklist = plan([cabinet, bench], selected=[cabinet, bench], offers=[cabinet, bench],
                         context={'vehicle_volume': 2000})
        self.assertEqual(checklist['status'], SIGN_READY)
        cab = line_by_id(checklist, 'cab1')
        self.assertEqual(cab['mode'], MODE_WHOLE)
        self.assertFalse(cab['consent']['granted'])
        self.assertEqual(cab['work_steps'][0].find('拆运'), -1)
        self.assertTrue(any('按整件整搬' in step for step in cab['work_steps']))
        self.assertFalse(any('拆运作业' in step or '按部件清单拆卸' in step
                             for step in cab['work_steps']))
        self.assertEqual(checklist['blocked_lines'], [])
        choice = checklist['system_decision']['cabinet_choices'][0]
        self.assertEqual(choice['decision'], MODE_WHOLE)
        self.assertIn(CONSENT_REQUIRED, choice['rejected_reasons'])
        # 清单全文不得出现该柜的拆卸工序。
        self.assertNotIn('按部件清单拆卸并编号', render_markdown(checklist))

    def test_consent_missing_and_whole_blocked_goes_manual_with_actions(self):
        meta = cabinet_meta(short_side_cm=120)  # 整件 120cm 过不了 100cm 电梯/车门
        cabinet = make_record('cab1', 'Big wardrobe', meta=meta)
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 400, 30))
        checklist = plan([cabinet, bench], selected=[cabinet, bench], offers=[cabinet, bench])
        self.assertEqual(checklist['status'], SIGN_MANUAL)
        self.assertFalse(checklist['signable'])
        self.assertEqual([line['id'] for line in checklist['lines']], ['bench1'])
        blocked = blocked_by_id(checklist, 'cab1')
        self.assertIn(CONSENT_REQUIRED, blocked['reasons'])
        self.assertIn(ELEVATOR_WHOLE, blocked['reasons'])
        self.assertIn('whole-cannot-pass-vehicle-door', blocked['reasons'])
        self.assertTrue(any('同意' in action for action in blocked['required_actions']))
        rendered = render_markdown(checklist)
        self.assertIn('不能签发的家具', rendered)
        self.assertIn('不得签发拆运派工', rendered)

    def test_part_too_wide_for_elevator_rejects_knock(self):
        meta = cabinet_meta(short_side_cm=120)
        meta['disassembly']['parts'][0]['pass_cm'] = 130  # 柜门部件 130cm
        cabinet = make_record('cab1', 'Big wardrobe', meta=meta)
        checklist = plan([cabinet], selected=[cabinet], offers=[cabinet],
                         context={'resident_consent': True})
        self.assertEqual(checklist['status'], SIGN_MANUAL)
        blocked = blocked_by_id(checklist, 'cab1')
        self.assertIn(ELEVATOR_PART, blocked['reasons'])
        self.assertIn('part-cannot-pass-vehicle-door', blocked['reasons'])
        self.assertNotIn('cab1', [line['id'] for line in checklist['lines']])

    def test_knock_capacity_shortage_rejects_knock_and_keeps_whole(self):
        meta = cabinet_meta()
        meta['volume_l'] = 500      # 整件 500L
        meta['mass_kg'] = 60
        meta['short_side_cm'] = 80  # 整件通道可行
        meta['disassembly']['parts'] = [
            {'name': '板件', 'quantity': 10, 'volume_l': 70, 'mass_kg': 6, 'pass_cm': 70},
        ]  # 拆后整套 700L/60kg，反而装不进本车与 bench 的合计
        cabinet = make_record('cab1', 'Big wardrobe', meta=meta)
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 400, 30))
        checklist = plan([cabinet, bench], selected=[cabinet, bench], offers=[cabinet, bench],
                         context={'resident_consent': True, 'vehicle_volume': 1000, 'vehicle_mass': 500})
        self.assertEqual(checklist['status'], SIGN_READY)
        cab = line_by_id(checklist, 'cab1')
        self.assertEqual(cab['mode'], MODE_WHOLE)
        choice = checklist['system_decision']['cabinet_choices'][0]
        self.assertEqual(choice['decision'], MODE_WHOLE)
        self.assertIn(CAPACITY, choice['rejected_reasons'])
        self.assertEqual(choice['rationale'], RATIONALE_WHOLE_PREFERRED)
        self.assertEqual(checklist['system_decision']['final_totals']['volume_l'], 900)

    def test_knock_time_overflow_rejects_knock(self):
        meta = cabinet_meta()
        meta['disassembly'].update(take_down_seconds=500, carry_seconds=200)
        meta['disassembly']['whole_carry_seconds'] = 200
        cabinet = make_record('cab1', 'Big wardrobe', meta=meta)
        checklist = plan([cabinet], selected=[cabinet], offers=[cabinet],
                         context={'resident_consent': True, 'window': [0, 600]})
        self.assertEqual(checklist['status'], SIGN_READY)
        cab = line_by_id(checklist, 'cab1')
        self.assertEqual(cab['mode'], MODE_WHOLE)
        choice = checklist['system_decision']['cabinet_choices'][0]
        self.assertIn(TIME_EXCEEDED, choice['rejected_reasons'])

        # 连整搬工时都超出时段时，整套清单不能签发。
        tight = plan([cabinet], selected=[cabinet], offers=[cabinet],
                     context={'resident_consent': True, 'window': [0, 100]})
        self.assertEqual(tight['status'], SIGN_MANUAL)
        self.assertIn(TIME_EXCEEDED, tight['reason_codes'])

    def test_knock_rescue_overload_rationale(self):
        meta = cabinet_meta()
        meta['volume_l'] = 900
        meta['mass_kg'] = 84
        meta['short_side_cm'] = 96
        meta['lift_width_cm'] = 100
        cabinet = make_record('cab1', 'Big wardrobe', meta=meta)
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 450, 35))
        lamp = make_record('lamp1', 'Lamp', group='lighting', meta=simple_meta('X20', 180, 15, 90, 54))
        stool = make_record('stool1', 'Stool', group='seating', meta=simple_meta('G11', 90, 6, 90, 38))
        shelf = make_record('shelf1', 'Shelf', group='storage', meta=simple_meta('G12', 80, 8, 80, 40))
        records = [cabinet, bench, lamp, stool, shelf]
        checklist = plan(records, selected=records, offers=records,
                         context={'resident_consent': True, 'vehicle_volume': 1500,
                                  'vehicle_mass': 200, 'door_width_cm': 100,
                                  'window': [12200, 15600]})
        self.assertEqual(checklist['status'], SIGN_READY)
        self.assertEqual(line_by_id(checklist, 'cab1')['mode'], MODE_DISASSEMBLED)
        choice = checklist['system_decision']['cabinet_choices'][0]
        self.assertEqual(choice['rationale'], RATIONALE_KNOCK_OVERLOAD_RESCUE)
        # 整件合计 1700L（900+450+180+90+80）超出 1500；拆后 300+其余=1100 可同车。
        self.assertFalse(checklist['system_decision']['baseline_whole']['capacity_ok'])
        self.assertEqual(checklist['system_decision']['final_totals']['volume_l'], 1100)

    def test_consent_map_and_list_grant_per_item(self):
        cabinet = make_record('cab1', 'Big wardrobe', meta=cabinet_meta())
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 400, 30))
        small = make_record('small1', 'Wood crate', group='storage', meta=simple_meta('G11', 200, 10, 90, 40))
        base_context = {'vehicle_volume': 1200, 'vehicle_mass': 200, 'door_width_cm': 100}
        for grant in ({'consent': {'cab1': True}}, {'consent': ['cab1']},
                     {'resident_consent': True}):
            context = dict(base_context)
            context.update(grant)
            checklist = plan([cabinet, bench, small], selected=[cabinet, bench],
                            offers=[cabinet, bench, small], context=context)
            self.assertEqual(checklist['status'], SIGN_READY, grant)
            self.assertEqual(line_by_id(checklist, 'cab1')['mode'], MODE_DISASSEMBLED, grant)

    def test_malformed_manifest_is_quarantined_as_evidence_not_crash(self):
        meta = cabinet_meta()
        meta['disassembly'] = {'parts': []}
        cabinet = make_record('cab1', 'Big wardrobe', meta=meta)
        checklist = plan([cabinet], selected=[cabinet], offers=[cabinet])
        self.assertTrue(any(error['id'] == 'cab1' and error['reason'] == 'invalid-disassembly-manifest'
                            for error in checklist['system_decision']['manifest_errors']))
        self.assertEqual(line_by_id(checklist, 'cab1')['mode'], MODE_WHOLE)

    def test_plan_is_deterministic(self):
        cabinet = make_record('cab1', 'Big wardrobe', meta=cabinet_meta())
        bench = make_record('bench1', 'Wood bench', group='seating', meta=simple_meta('W28', 400, 30))
        kwargs = dict(records=[cabinet, bench], selected=[cabinet, bench],
                      offers=[cabinet, bench], context={'resident_consent': True})
        first = plan(**kwargs)
        second = plan(**kwargs)
        self.assertEqual(first, second)


class TestMovingPlanIntegration(CaseData):
    def test_canonical_demo_checklist_respects_consent_and_capacity(self):
        checklist = build_moving_checklist(self.query, self.choice, self.offers, self.source, self.frame)
        self.assertEqual(checklist['status'], SIGN_MANUAL)
        self.assertEqual([line['id'] for line in checklist['lines']], ['lift-2', 'lift-8'])
        blocked = blocked_by_id(checklist, 'lift-9')
        self.assertIn(CONSENT_REQUIRED, blocked['reasons'])
        self.assertIn(ELEVATOR_WHOLE, blocked['reasons'])
        self.assertIn(CAPACITY, blocked['reasons'])
        # 拆运备选即便补同意也过不了当前 950L/90kg 单车容量。
        knock_gate = blocked['alternative_plan_gates'][MODE_DISASSEMBLED]
        self.assertFalse(knock_gate['capacity_ok'])
        self.assertTrue(knock_gate['time_ok'])

    def test_receipt_carries_checklist_and_keeps_legacy_work(self):
        receipt = self.desk.decide(self.request, self.actor)
        self.assertEqual(receipt['status'], 'stage-shared-vehicle')
        self.assertEqual(receipt['items'][0]['id'], 'lift-2')
        self.assertIn('moving_checklist', receipt)
        self.assertEqual(receipt['moving_plan'], receipt['moving_checklist'])
        self.assertEqual(receipt['moving_checklist']['status'], SIGN_MANUAL)
        # 批处理与在线决策仍逐字节一致（TRAP-53 链路）。
        alternate = {'text': '?', 'context': self.request['context']}
        batch = self.desk.batch([alternate, self.request, alternate], self.actor)
        self.assertEqual(batch['results'][1], receipt)

    def test_consent_package_end_to_end_emits_signed_checklist(self):
        package = fixture_at(PACKAGE)
        with TemporaryDirectory() as scratch:
            desk = LiftDesk(Path(scratch) / 'trip.sqlite', lambda: package['clock'])
            desk.seed(package)
            receipt = desk.decide(package['request'], sample_actor(package))
        checklist = receipt['moving_checklist']
        self.assertEqual(checklist['status'], SIGN_READY)
        self.assertTrue(checklist['signable'])
        wardrobe = line_by_id(checklist, 'trip-wardrobe')
        self.assertEqual(wardrobe['mode'], MODE_DISASSEMBLED)
        self.assertEqual(wardrobe['collect'], 'W27')
        for key in package['expected']['whole']:
            self.assertEqual(line_by_id(checklist, key)['mode'], MODE_WHOLE)
        markdown = render_markdown(checklist)
        self.assertIn('# 同路回收 · 现场搬运清单', markdown)
        self.assertIn('实木柜门', markdown)
        self.assertIn('route-van-07', markdown)
        self.assertIn('[x] **住户同意**', markdown)
        self.assertIn('[x] **容量**', markdown)


if __name__ == '__main__':
    unittest.main()
