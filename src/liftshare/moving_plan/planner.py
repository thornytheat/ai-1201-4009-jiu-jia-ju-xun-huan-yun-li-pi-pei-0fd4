"""搬运方式裁决：整搬 vs 拆运。

裁决顺序（每条规则都可归因、可在清单证据中复查）：

1. 候选来自发布时钟下可见且未被 hold 撤出、通过库存/处理要求闸门的档案；
   已由排序选出的家具是本趟承诺线，带合法拆运清单的大柜即使被“整件尺寸”
   闸门拦下，也作为拆运候选重新裁决（这正是对“按整件大小估算”的升级）。
2. 每件家具评估两种搬法的通道（电梯 + 车门）、容量 footprint 与上门工时。
3. 拆运的硬前提：住户同意、每件部件过梯/过门、整套体积质量与同车货物合计
   不超过单车容量、总工时不超过预约上门时段。任一不满足即拒绝该搬法。
4. 两种搬法都可行且赶得上时段时，系统按业务目标定案：拆运只有在能腾出容量、
   多捎至少 ``min_extra_items_to_switch`` 件小件（或挽救整件装不下的承诺线）
   时才采用；否则选整搬以节省上门工时。
5. 没有任何已授权可行搬法的家具进入 ``blocked_lines``，清单状态为
   ``manual-review``，只产出待办行动，绝不生成越权拆卸工序。
"""
from dataclasses import dataclass
from ..domain import InputError, integer
from ..lift_capacity.contracts import HoldIndex
from ..lift_capacity.restrictions import allowed
from .contracts import (
    MODE_WHOLE, MODE_DISASSEMBLED, MODE_LABELS, SIGN_READY, SIGN_MANUAL,
    CONSENT_REQUIRED, ELEVATOR_WHOLE, DOOR_WHOLE, ELEVATOR_PART, DOOR_PART,
    CAPACITY, CAPACITY_VOLUME, CAPACITY_MASS, TIME_EXCEEDED, MANIFEST_INVALID,
    DIMENSIONS_MISSING,
    RATIONALE_WHOLE_ONLY, RATIONALE_WHOLE_PREFERRED, RATIONALE_KNOCK_REQUIRED,
    RATIONALE_KNOCK_CAPACITY_GAIN, RATIONALE_KNOCK_OVERLOAD_RESCUE,
    MovingPlanConfig, Consent, appointment_window, vehicle_limits, disassembly_spec,
    ModeOption, LinePlan,
)
from .instructions import whole_steps, knock_steps, required_actions_for


@dataclass
class Simulation:
    modes: dict
    extras: tuple
    total_volume: int
    total_mass: int
    total_work: int
    scope_volume: int
    scope_mass: int
    scope_work: int
    capacity_ok: bool
    time_ok: bool
    dropped: tuple = ()

    @property
    def feasible(self):
        return self.capacity_ok and self.time_ok


def _measured(record, key, label, maximum):
    return integer(record.dimensions.get(key, 0), f'{label} of {record.key}', 0, maximum)


def evaluate_whole(record, door_cm, config, spec=None):
    volume = _measured(record, 'volume_l', 'volume_l', 100000)
    mass = _measured(record, 'mass_kg', 'mass_kg', 10000)
    elevator = _measured(record, 'lift_width_cm', 'lift_width_cm', 400)
    pass_cm = _measured(record, 'short_side_cm', 'short_side_cm', 400)
    reasons = []
    if not (volume and mass and elevator and pass_cm):
        reasons.append(DIMENSIONS_MISSING)
    else:
        if pass_cm > elevator:
            reasons.append(ELEVATOR_WHOLE)
        if pass_cm > door_cm:
            reasons.append(DOOR_WHOLE)
    if spec is not None:
        work = spec.whole_work_seconds(config, mass)
    else:
        work = config.default_whole_work(mass) if mass else 0
    return ModeOption(MODE_WHOLE, not reasons, tuple(reasons), volume, mass, pass_cm, work)


def evaluate_knock(record, spec, consent, door_cm, config):
    reasons = []
    consent_ok = consent.granted_for(record.key, spec)
    if not consent_ok:
        reasons.append(CONSENT_REQUIRED)
    elevator = _measured(record, 'lift_width_cm', 'lift_width_cm', 400)
    if not elevator:
        reasons.append(DIMENSIONS_MISSING)
    for part in spec.parts:
        if elevator and part.pass_cm > elevator:
            reasons.append(ELEVATOR_PART)
            break
    for part in spec.parts:
        if part.pass_cm > door_cm:
            reasons.append(DOOR_PART)
            break
    work = spec.knockdown_work_seconds(config)
    return ModeOption(MODE_DISASSEMBLED, not reasons, tuple(dict.fromkeys(reasons)),
                      spec.volume_l, spec.mass_kg, spec.max_pass_cm, work,
                      consent_ok, spec.parts)


def _candidate_records(query, source, frame):
    """可见、未被 hold 撤出、通过库存/处理要求的档案；同时回收清单解析错误。"""
    holds = HoldIndex.parse(frame.data.get('holds', []))
    config = frame.data.get('config', {})
    records = []
    manifest_errors = []
    for record in source.records:
        if holds.blocked(record, query):
            continue
        try:
            judgment = allowed(record, query, config)
        except InputError:
            manifest_errors.append({'id': record.key, 'reason': 'invalid-operational-metadata'})
            continue
        if not judgment.allowed:
            continue
        try:
            spec = disassembly_spec(record)
        except InputError as exc:
            manifest_errors.append({'id': record.key, 'reason': MANIFEST_INVALID, 'detail': str(exc)})
            spec = None
        records.append((record, spec))
    return records, manifest_errors


def _part_dicts(spec, elevator_cm, door_cm):
    return [{'name': part.name, 'quantity': part.quantity,
             'volume_l': part.volume_l, 'mass_kg': part.mass_kg, 'pass_cm': part.pass_cm,
             'total_volume_l': part.total_volume_l, 'total_mass_kg': part.total_mass_kg,
             'elevator_fit': part.pass_cm <= elevator_cm,
             'vehicle_door_fit': part.pass_cm <= door_cm} for part in spec.parts]


def _plan_gate(volume, mass, work, vehicle_volume, vehicle_mass, window_seconds):
    reasons = []
    if volume > vehicle_volume:
        reasons.append(CAPACITY_VOLUME)
    if mass > vehicle_mass:
        reasons.append(CAPACITY_MASS)
    if reasons:
        reasons.append(CAPACITY)
    if work > window_seconds:
        reasons.append(TIME_EXCEEDED)
    return {'capacity_ok': volume <= vehicle_volume and mass <= vehicle_mass,
            'time_ok': work <= window_seconds,
            'volume_l': volume, 'mass_kg': mass, 'work_seconds': work,
            'reasons': tuple(dict.fromkeys(reasons))}


def build_checklist(query, selection, offers, source, frame):
    config = MovingPlanConfig.parse(frame.data.get('config', {}).get('moving_plan', {}))
    consent = Consent.parse(query.loading_requirements)
    window_start, window_stop = appointment_window(query)
    window_seconds = window_stop - window_start
    vehicle_volume, vehicle_mass, door_cm, vehicle_id = vehicle_limits(query)

    candidates, manifest_errors = _candidate_records(query, source, frame)
    spec_by_key = {rec.key: spec for rec, spec in candidates if spec is not None}
    record_by_key = {rec.key: rec for rec, _ in candidates}

    selected_keys = list(dict.fromkeys(entry.record.key for entry in selection.selected_loads))
    selected_set = set(selected_keys)
    offer_score = {entry.record.key: entry.score for entry in offers}

    # 本趟范围 = 排序承诺线 + 带合法拆运清单的大柜（整件估算漏掉的拆运候选）。
    scope_keys = [key for key in dict.fromkeys([*selected_keys, *sorted(spec_by_key.keys())])
                  if key in record_by_key]
    scope_set = set(scope_keys)

    # 可多捎的小件池：召回链路里通过闸门、但未进入本趟范围的候选，按召回分排序。
    extra_candidates = []
    seen_extra = set()
    for entry in offers:
        rec = entry.record
        if rec.key in scope_set or rec.key in seen_extra or rec.key not in record_by_key:
            continue
        seen_extra.add(rec.key)
        extra_candidates.append(rec)
    extra_candidates.sort(key=lambda rec: (-offer_score.get(rec.key, 0.0), rec.key))

    # 评估每条范围线的两种搬法。
    lines = {}
    for key in scope_keys:
        rec = record_by_key[key]
        spec = spec_by_key.get(key)
        whole = evaluate_whole(rec, door_cm, config, spec)
        knock = evaluate_knock(rec, spec, consent, door_cm, config) if spec is not None else None
        origin = 'selected' if key in selected_set else 'cabinet-candidate'
        lines[key] = LinePlan(record=rec, origin=origin, spec=spec, whole=whole, knock=knock,
                              door_cm=door_cm, vehicle_id=vehicle_id, consent_source=consent.source)

    whole_evals = {rec.key: evaluate_whole(rec, door_cm, config) for rec in extra_candidates}

    # 至少有一种本地已授权且通过通道的搬法，才进入可签发的优化集合。
    active_keys = [key for key in scope_keys
                   if lines[key].whole.available or (lines[key].knock is not None and lines[key].knock.available)]
    blocked_keys = [key for key in scope_keys if key not in active_keys]
    active_set = set(active_keys)

    def simulate(modes, keys=None):
        keys = active_keys if keys is None else keys
        scope_vol = scope_mass = scope_work = 0
        for key in keys:
            line = lines[key]
            option = line.knock if modes.get(key) == MODE_DISASSEMBLED and line.knock is not None else line.whole
            scope_vol += option.volume_l
            scope_mass += option.mass_kg
            scope_work += option.work_seconds
        capacity_ok = scope_vol <= vehicle_volume and scope_mass <= vehicle_mass
        extras = []
        extra_vol = extra_mass = extra_work = 0
        dropped = []
        for rec in extra_candidates:
            option = whole_evals[rec.key]
            if not option.available:
                dropped.append({'id': rec.key, 'label': rec.label, 'origin': 'small-item',
                               'reason': ';'.join(option.reasons)})
                continue
            if scope_vol + extra_vol + option.volume_l > vehicle_volume or \
               scope_mass + extra_mass + option.mass_kg > vehicle_mass:
                dropped.append({'id': rec.key, 'label': rec.label, 'origin': 'small-item',
                               'reason': CAPACITY})
                continue
            if scope_work + extra_work + option.work_seconds > window_seconds:
                dropped.append({'id': rec.key, 'label': rec.label, 'origin': 'small-item',
                               'reason': TIME_EXCEEDED})
                continue
            extras.append(rec)
            extra_vol += option.volume_l
            extra_mass += option.mass_kg
            extra_work += option.work_seconds
        total_work = scope_work + extra_work
        time_ok = total_work <= window_seconds
        return Simulation(modes=dict(modes), extras=tuple(extras),
                          total_volume=scope_vol + extra_vol, total_mass=scope_mass + extra_mass,
                          total_work=total_work, scope_volume=scope_vol, scope_mass=scope_mass,
                          scope_work=scope_work, capacity_ok=capacity_ok, time_ok=time_ok,
                          dropped=tuple(dropped))

    # 基线：可执行线全部整件。
    baseline_modes = {key: MODE_WHOLE for key in active_keys}
    baseline = simulate(baseline_modes)

    # 逐柜尝试切换拆运：仅当硬闸门通过且带来小件增益（或挽救整件超载）时采用。
    modes = dict(baseline_modes)
    choices = []
    for key in sorted(k for k in active_keys if lines[k].spec is not None):
        line = lines[key]
        current = simulate(modes)
        trace = {'id': key, 'label': line.record.label,
                 'whole': line.whole.to_dict(),
                 'disassembled': line.knock.to_dict() if line.knock else None,
                 'baseline_extra_count': len(current.extras),
                 'switch_extra_count': None, 'decision': None, 'rationale': None,
                 'rejected_reasons': []}
        # 两种搬法都本地可行才进入“系统择优”；否则按唯一可行搬法定案。
        if not line.whole.available:
            modes[key] = MODE_DISASSEMBLED
            line.chosen_mode = MODE_DISASSEMBLED
            line.rationale = RATIONALE_KNOCK_REQUIRED
            trace.update(decision=MODE_DISASSEMBLED, rationale=RATIONALE_KNOCK_REQUIRED)
            choices.append(trace)
            continue
        if line.knock is None or not line.knock.available:
            modes[key] = MODE_WHOLE
            line.chosen_mode = MODE_WHOLE
            line.rationale = RATIONALE_WHOLE_ONLY
            trace.update(decision=MODE_WHOLE, rationale=RATIONALE_WHOLE_ONLY,
                         rejected_reasons=list(line.knock.reasons if line.knock else (MANIFEST_INVALID,)))
            choices.append(trace)
            continue
        trial_modes = dict(modes)
        trial_modes[key] = MODE_DISASSEMBLED
        trial = simulate(trial_modes)
        gain = len(trial.extras) - len(current.extras)
        trace['switch_extra_count'] = len(trial.extras)
        scope_over_whole = not current.capacity_ok
        if trial.feasible and (gain >= config.min_extra_items_to_switch or
                              (scope_over_whole and trial.capacity_ok)):
            modes[key] = MODE_DISASSEMBLED
            if gain >= config.min_extra_items_to_switch:
                rationale = RATIONALE_KNOCK_CAPACITY_GAIN
            elif scope_over_whole and trial.capacity_ok:
                rationale = RATIONALE_KNOCK_OVERLOAD_RESCUE
            else:
                rationale = RATIONALE_KNOCK_REQUIRED
            line.chosen_mode = MODE_DISASSEMBLED
            line.rationale = rationale
            trace.update(decision=MODE_DISASSEMBLED, rationale=rationale)
        else:
            modes[key] = MODE_WHOLE
            line.chosen_mode = MODE_WHOLE
            if not trial.capacity_ok:
                trace['rejected_reasons'].append(CAPACITY)
            if not trial.time_ok:
                trace['rejected_reasons'].append(TIME_EXCEEDED)
            rationale = RATIONALE_WHOLE_PREFERRED
            line.rationale = rationale
            trace.update(decision=MODE_WHOLE, rationale=rationale,
                         rejected_reasons=sorted(set(trace['rejected_reasons'])))
        choices.append(trace)

    for key in active_keys:
        lines[key].chosen_mode = modes[key]

    final = simulate(modes)

    # 为被阻塞家具计算每种备选搬法相对于“可执行核心 + 已定模式”的计划级闸门证据，
    # 让“容量不够就拒绝这种搬法 / 超时不能签”在清单里有据可查。
    blocked_entries = []
    blocked_reason_set = set()
    core_volume, core_mass, core_work = final.scope_volume, final.scope_mass, final.scope_work
    for key in blocked_keys:
        line = lines[key]
        rec = line.record
        reasons = set(line.whole.reasons)
        alt_gates = {}
        whole_gate = _plan_gate(core_volume + line.whole.volume_l,
                                core_mass + line.whole.mass_kg,
                                core_work + line.whole.work_seconds,
                                vehicle_volume, vehicle_mass, window_seconds)
        alt_gates[MODE_WHOLE] = whole_gate
        reasons.update(whole_gate['reasons'])
        knock_gate = None
        if line.knock is not None:
            reasons.update(line.knock.reasons)
            knock_gate = _plan_gate(core_volume + line.knock.volume_l,
                                    core_mass + line.knock.mass_kg,
                                    core_work + line.knock.work_seconds,
                                    vehicle_volume, vehicle_mass, window_seconds)
            alt_gates[MODE_DISASSEMBLED] = knock_gate
            reasons.update(knock_gate['reasons'])
        blocked_reason_set.update(reasons)
        blocked_entries.append({
            'id': rec.key, 'label': rec.label, 'group': rec.group,
            'collect': str(rec.dimensions.get('collection_code', rec.key)),
            'mode': None, 'mode_label': '未签发',
            'whole': line.whole.to_dict(),
            'disassembled': line.knock.to_dict() if line.knock else None,
            'alternative_plan_gates': {mode: gate for mode, gate in alt_gates.items()},
            'reasons': sorted(reasons),
            'required_actions': list(required_actions_for(sorted(reasons))),
        })

    # 装车顺序（重且大的靠车头），与 loading_sheet 的排序口径一致。
    included = []
    for key in active_keys:
        line = lines[key]
        option = line.knock if line.chosen_mode == MODE_DISASSEMBLED else line.whole
        included.append((key, line, option))
    extra_sorted = sorted(final.extras,
                          key=lambda rec: (-whole_evals[rec.key].mass_kg,
                                           -whole_evals[rec.key].volume_l, rec.key))
    ordered = sorted(included, key=lambda item: (-item[2].mass_kg, -item[2].volume_l, item[0]))
    load_order = {key: slot for slot, (key, _, _) in enumerate(ordered, 1)}
    extra_order = {rec.key: slot for slot, rec in enumerate(extra_sorted, start=len(ordered) + 1)}
    for key in active_keys:
        lines[key].load_order = load_order[key]

    line_dicts = []
    for key in active_keys:
        line = lines[key]
        chosen = line.chosen_mode
        option = line.knock if chosen == MODE_DISASSEMBLED else line.whole
        rec = line.record
        elevator_cm = _measured(rec, 'lift_width_cm', 'lift_width_cm', 400)
        consent_ok = consent.granted_for(rec.key, line.spec) if line.spec else True
        fit = {'consent': consent_ok,
               'elevator': option.pass_cm <= elevator_cm if elevator_cm else False,
               'vehicle_door': option.pass_cm <= door_cm,
               'vehicle_capacity': final.capacity_ok,
               'within_window': final.time_ok}
        if chosen == MODE_DISASSEMBLED and line.spec is not None:
            steps = knock_steps(line, window_start, window_stop, window_seconds,
                                final.total_work, line.load_order)
        else:
            steps = whole_steps(line, window_start, window_stop, window_seconds, line.load_order)
        line_dicts.append({
            'seq': line.load_order,
            'id': rec.key, 'label': rec.label, 'group': rec.group,
            'collect': str(rec.dimensions.get('collection_code', rec.key)),
            'zone': rec.dimensions.get('zone', ''),
            'origin': line.origin,
            'mode': chosen, 'mode_label': MODE_LABELS[chosen],
            'consent': {'required': bool(line.spec and line.spec.consent_required),
                        'granted': consent_ok, 'source': consent.source},
            'elevator_cm': elevator_cm, 'door_width_cm': door_cm, 'pass_cm': option.pass_cm,
            'volume_l': option.volume_l, 'mass_kg': option.mass_kg,
            'work_seconds': option.work_seconds,
            'part_count': line.spec.part_count if chosen == MODE_DISASSEMBLED and line.spec else 0,
            'parts': _part_dicts(line.spec, elevator_cm, door_cm)
                     if chosen == MODE_DISASSEMBLED and line.spec else [],
            'fit': fit, 'reasons': [], 'rationale': line.rationale,
            'work_steps': list(steps),
        })
    for rec in extra_sorted:
        option = whole_evals[rec.key]
        elevator_cm = _measured(rec, 'lift_width_cm', 'lift_width_cm', 400)
        fake = LinePlan(record=rec, origin='small-item', spec=None, whole=option, knock=None,
                        chosen_mode=MODE_WHOLE, included_extra=True, load_order=extra_order[rec.key],
                        door_cm=door_cm, vehicle_id=vehicle_id, consent_source=consent.source)
        steps = whole_steps(fake, window_start, window_stop, window_seconds, fake.load_order)
        line_dicts.append({
            'seq': fake.load_order, 'id': rec.key, 'label': rec.label, 'group': rec.group,
            'collect': str(rec.dimensions.get('collection_code', rec.key)),
            'zone': rec.dimensions.get('zone', ''), 'origin': 'extra-small-item',
            'mode': MODE_WHOLE, 'mode_label': MODE_LABELS[MODE_WHOLE],
            'consent': {'required': False, 'granted': True, 'source': 'not-required'},
            'elevator_cm': elevator_cm, 'door_width_cm': door_cm, 'pass_cm': option.pass_cm,
            'volume_l': option.volume_l, 'mass_kg': option.mass_kg,
            'work_seconds': option.work_seconds, 'part_count': 0, 'parts': [],
            'fit': {'consent': True, 'elevator': option.pass_cm <= elevator_cm,
                    'vehicle_door': option.pass_cm <= door_cm,
                    'vehicle_capacity': final.capacity_ok, 'within_window': final.time_ok},
            'reasons': [], 'rationale': 'knockdown-capacity-headroom-carried-small-item',
            'work_steps': list(steps),
        })

    planned_volume = sum(item['volume_l'] for item in line_dicts)
    planned_mass = sum(item['mass_kg'] for item in line_dicts)
    planned_work = sum(item['work_seconds'] for item in line_dicts)

    plan_reasons = set()
    if not final.capacity_ok:
        plan_reasons.add(CAPACITY)
    if not final.time_ok:
        plan_reasons.add(TIME_EXCEEDED)
    all_reasons = sorted(blocked_reason_set | plan_reasons)

    signable = not blocked_entries and final.feasible and bool(line_dicts)
    status = SIGN_READY if signable else SIGN_MANUAL

    checks = ['resident-consent-verified-for-disassembly',
              'all-disassembled-parts-pass-elevator',
              'complete-parts-set-on-same-vehicle',
              'vehicle-volume-and-mass-within-limits',
              'on-site-work-within-appointment-window']
    if status != SIGN_READY:
        checks = [f'blocked:{code}' for code in all_reasons] or ['manual-review-required']

    decision_summary = {
        'policy': 'system-mode-decision-v1',
        'rule': '两种搬法都赶得上预约时段时由系统定案：整搬省上门工时；拆运仅在腾出容量多捎小件（或挽救超载）时采用。',
        'appointment_window': [window_start, window_stop],
        'window_seconds': window_seconds,
        'vehicle': {'vehicle_id': vehicle_id, 'volume_l': vehicle_volume,
                     'mass_kg': vehicle_mass, 'door_width_cm': door_cm,
                     'single_vehicle': True},
        'baseline_whole': {'feasible': baseline.feasible, 'capacity_ok': baseline.capacity_ok,
                           'time_ok': baseline.time_ok,
                           'total_volume_l': baseline.total_volume,
                           'total_mass_kg': baseline.total_mass,
                           'total_work_seconds': baseline.total_work,
                           'extra_items': [r.key for r in baseline.extras],
                           'dropped': list(baseline.dropped)},
        'final_totals': {'volume_l': planned_volume, 'mass_kg': planned_mass,
                         'work_seconds': planned_work,
                         'volume_headroom_l': max(0, vehicle_volume - planned_volume),
                         'mass_headroom_kg': max(0, vehicle_mass - planned_mass),
                         'time_headroom_seconds': max(0, window_seconds - planned_work),
                         'lines': len(line_dicts),
                         'whole_lines': sum(1 for item in line_dicts if item['mode'] == MODE_WHOLE),
                         'disassembled_lines': sum(1 for item in line_dicts if item['mode'] == MODE_DISASSEMBLED),
                         'extra_small_items': [r.key for r in final.extras]},
        'cabinet_choices': choices,
        'dropped_extra_items': list(final.dropped),
        'manifest_errors': manifest_errors,
    }

    return {
        'status': status,
        'signable': signable,
        'title': '同路回收搬运清单（整搬/拆运裁决）',
        'system_decision': decision_summary,
        'lines': sorted(line_dicts, key=lambda item: item['seq']),
        'blocked_lines': blocked_entries,
        'checks': checks,
        'reason_codes': all_reasons,
        'required_actions': list(required_actions_for(all_reasons)) if not signable else [],
        'edition': {'cursor': frame.pickup_revision.cursor,
                    'generation': frame.pickup_revision.generation,
                    'edition_digest': frame.pickup_revision.digest},
        'route_notes': list(query.route_notes),
    }
