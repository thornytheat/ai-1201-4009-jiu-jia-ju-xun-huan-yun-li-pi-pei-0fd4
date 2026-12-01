"""把搬运清单字典渲染成现场可打印、可照做的中文 Markdown 工单。"""
from .contracts import (
    SIGN_READY, RATIONALE_LABELS, MODE_LABELS,
    CONSENT_REQUIRED, ELEVATOR_WHOLE, DOOR_WHOLE, ELEVATOR_PART, DOOR_PART,
    CAPACITY, TIME_EXCEEDED,
)


def _mm(seconds):
    return f'{round(seconds / 60, 1):g}'


def _window_text(decision):
    start, stop = decision['appointment_window']
    return f'{start}–{stop}（时段长 {decision["window_seconds"]} 秒，约 {_mm(decision["window_seconds"])} 分钟）'


def render_markdown(checklist):
    decision = checklist['system_decision']
    totals = decision['final_totals']
    vehicle = decision['vehicle']
    ready = checklist['status'] == SIGN_READY
    sections = []
    number = 0

    def heading(title):
        nonlocal number
        number += 1
        sections.append(f'## {number}、{title}')
        sections.append('')

    out = []
    out.append('# 同路回收 · 现场搬运清单')
    out.append('')
    out.append(f'- 清单状态：**{"✅ 可签发，照单作业" if ready else "⚠️ 暂不能签发（需按文末行动项处理）"}**')
    out.append(f'- 预约上门时段：{_window_text(decision)}')
    out.append(f'- 车辆：{vehicle["vehicle_id"]}（容积 {vehicle["volume_l"]}L / 载重 {vehicle["mass_kg"]}kg / 车门宽 {vehicle["door_width_cm"]}cm，单辆车）')
    out.append(f'- 本趟定案：整搬 {totals["whole_lines"]} 件，拆运 {totals["disassembled_lines"]} 件，'
               f'另多捎小件 {len(totals["extra_small_items"])} 件（{("、".join(totals["extra_small_items"]) or "无")}）')
    out.append(f'- 合并占用：{totals["volume_l"]}L（余 {totals["volume_headroom_l"]}L）、'
               f'{totals["mass_kg"]}kg（余 {totals["mass_headroom_kg"]}kg）、'
               f'上门工时 {totals["work_seconds"]}s（时段余量 {totals["time_headroom_seconds"]}s）')
    edition = checklist['edition']
    out.append(f'- 发布版本：cursor {edition["cursor"]} / generation {edition["generation"]} / '
               f'digest `{edition["edition_digest"][:12]}`')
    if checklist.get('route_notes'):
        out.append(f'- 路线备注：{"；".join(checklist["route_notes"])}')
    out.append('')

    heading('系统怎么定的这趟搬法')
    out.extend(sections)
    sections.clear()
    out.append('> ' + decision['rule'])
    out.append('')
    baseline = decision['baseline_whole']
    out.append(f'- 整件估算基线：容量{"通过" if baseline["capacity_ok"] else "不足"}、'
               f'工时{"在时段内" if baseline["time_ok"] else "超时"}；'
               f'合计 {baseline["total_volume_l"]}L / {baseline["total_mass_kg"]}kg / {baseline["total_work_seconds"]}s，'
               f'可捎小件 {len(baseline["extra_items"])} 件。')
    for choice in decision['cabinet_choices']:
        label = f'{choice["id"]}《{choice["label"]}》'
        rationale_zh = RATIONALE_LABELS.get(choice['rationale'], choice['rationale'] or '')
        if choice['decision'] == 'disassembled':
            knock = choice['disassembled'] or {}
            out.append(f'- {label}：**拆运**。{rationale_zh}（依据码 `{choice["rationale"]}`）；'
                       f'拆后 {knock["volume_l"]}L/{knock["mass_kg"]}kg、{knock["part_count"]} 件、'
                       f'工时 {knock["work_seconds"]}s；切换后可捎小件 {choice["switch_extra_count"]} 件'
                       f'（整件基线 {choice["baseline_extra_count"]} 件）。')
        elif choice['decision'] == 'whole':
            rej = '、'.join(choice.get('rejected_reasons', [])) or '无'
            out.append(f'- {label}：**整搬**。{rationale_zh}（依据码 `{choice["rationale"]}`）；'
                       f'整搬 {choice["whole"]["volume_l"]}L/{choice["whole"]["mass_kg"]}kg、'
                       f'工时 {choice["whole"]["work_seconds"]}s；拆运方案未采用/未授权（原因：{rej}）。')
    dropped = decision.get('dropped_extra_items', [])
    if dropped:
        out.append('- 未能捎带的候选小件：')
        for item in dropped:
            out.append(f'  - {item["id"]}《{item["label"]}》：`{item["reason"]}`')
    if decision.get('manifest_errors'):
        out.append('- 档案清单异常：' + '；'.join(f'{e["id"]}({e["reason"]})' for e in decision['manifest_errors']))
    out.append('')

    heading('这趟哪些家具整搬、哪些拆运（按装车顺序）')
    out.extend(sections)
    sections.clear()
    out.append('| 车装序 | 收集码 | 家具 | 定案 | 来源 | 体积L | 质量kg | 过边cm | 工时s | 同意 |')
    out.append('|---|---|---|---|---|---:|---:|---:|---:|---|')
    for line in checklist['lines']:
        consent = '已授权' if line['consent']['granted'] else ('无需' if not line['consent']['required'] else '**缺失**')
        out.append(f'| {line["seq"]} | {line["collect"]} | {line["label"]}（{line["id"]}） | '
                   f'**{line["mode_label"]}** | {line["origin"]} | {line["volume_l"]} | {line["mass_kg"]} | '
                   f'{line["pass_cm"]} | {line["work_seconds"]} | {consent} |')
    out.append('')

    whole_lines = [line for line in checklist['lines'] if line['mode'] == 'whole']
    knock_lines = [line for line in checklist['lines'] if line['mode'] == 'disassembled']

    heading('整搬件作业卡')
    out.extend(sections)
    sections.clear()
    if not whole_lines:
        out.append('（本趟无整搬件）')
        out.append('')
    for line in whole_lines:
        out.append(f'### {line["seq"]}. [{line["collect"]}] {line["label"]} —— 整搬')
        out.append('')
        for step in line['work_steps']:
            out.append(f'- [ ] {step}')
        out.append('')

    heading('拆运件作业卡（须先有住户同意）')
    out.extend(sections)
    sections.clear()
    if not knock_lines:
        out.append('（本趟无拆运件；任何拆卸都必须先取得住户同意，系统不会越权派拆工。）')
        out.append('')
    for line in knock_lines:
        out.append(f'### {line["seq"]}. [{line["collect"]}] {line["label"]} —— 拆运')
        out.append('')
        out.append(f'**部件整套清单（共 {line["part_count"]} 件，须整套过电梯、装同一辆车）：**')
        out.append('')
        out.append('| 部件 | 数量 | 单件体积L | 单件质量kg | 过边cm | 合计L | 合计kg | 过电梯 | 过车门 |')
        out.append('|---|---:|---:|---:|---:|---:|---:|:---:|:---:|')
        for part in line['parts']:
            out.append(f'| {part["name"]} | {part["quantity"]} | {part["volume_l"]} | {part["mass_kg"]} | '
                       f'{part["pass_cm"]} | {part["total_volume_l"]} | {part["total_mass_kg"]} | '
                       f'{"✅" if part["elevator_fit"] else "❌"} | {"✅" if part["vehicle_door_fit"] else "❌"} |')
        out.append('')
        out.append('**现场工序：**')
        out.append('')
        for step in line['work_steps']:
            out.append(f'- [ ] {step}')
        out.append('')

    heading('不能签发的家具（需处理后重跑清单）')
    out.extend(sections)
    sections.clear()
    if not checklist['blocked_lines']:
        out.append('（无：本趟所有家具均有已授权且通过硬闸门的搬法。）')
        out.append('')
    for line in checklist['blocked_lines']:
        out.append(f'### {line["collect"]} [{line["id"]}] {line["label"]} —— 未签发')
        out.append('')
        out.append(f'- 阻塞原因：{("、".join(line["reasons"]) or "无可行搬法")}')
        gates = line.get('alternative_plan_gates', {})
        for mode, gate in gates.items():
            label = MODE_LABELS.get(mode, mode)
            out.append(f'  - 备选{label}合并测算：{gate["volume_l"]}L/{gate["mass_kg"]}kg/{gate["work_seconds"]}s，'
                       f'容量{"通过" if gate["capacity_ok"] else "不足"}、时段{"通过" if gate["time_ok"] else "超时"}'
                       + (f'（{"、".join(gate["reasons"])}）' if gate['reasons'] else ''))
        for action in line['required_actions']:
            out.append(f'- 行动：{action}')
        out.append('')

    heading('发车前硬检查（逐项打勾）')
    out.extend(sections)
    sections.clear()
    codes = set(checklist.get('reason_codes', []))
    gate_items = [
        ('住户同意', all(l['consent']['granted'] for l in knock_lines)
         and CONSENT_REQUIRED not in codes,
         '所有拆运件均有住户明确同意；无同意只整搬、不派拆。'),
        ('整套过电梯',
         (all(p['elevator_fit'] for l in knock_lines for p in l['parts']) or not knock_lines)
         and not ({ELEVATOR_PART, ELEVATOR_WHOLE} & codes),
         '拆运部件逐件过电梯，最大过边不超过电梯宽。'),
        ('整套同车', all(l['fit']['vehicle_capacity'] for l in checklist['lines'])
         and CAPACITY not in codes,
         '拆运整套部件与同车货物装同一辆车，无跨车散件。'),
        ('容量', totals['volume_l'] <= vehicle['volume_l'] and totals['mass_kg'] <= vehicle['mass_kg']
         and CAPACITY not in codes,
         f'执行清单体积 {totals["volume_l"]}/{vehicle["volume_l"]}L，质量 {totals["mass_kg"]}/{vehicle["mass_kg"]}kg'
         '（被阻塞家具的备选测算见第五节）。'),
        ('上门时段', totals['work_seconds'] <= decision['window_seconds']
         and TIME_EXCEEDED not in codes,
         f'拆装加搬运 {totals["work_seconds"]}s ≤ 预约时段 {decision["window_seconds"]}s。'),
        ('车门通道', all(l['fit']['vehicle_door'] for l in checklist['lines'])
         and not ({DOOR_PART, DOOR_WHOLE} & codes),
         '每件/每部件控制边不超过车辆门宽。'),
    ]
    for name, ok, detail in gate_items:
        out.append(f'- [{"x" if ok else " "}] **{name}**：{detail}')
    out.append('')

    heading('签发与交接')
    out.extend(sections)
    sections.clear()
    if ready:
        out.append('- 调度员核对以上闸门全部通过后签发；车长按第二节目录装车，按第三/四节作业卡施工。')
    else:
        out.append('- 本清单存在未通过闸门的搬法，**不得签发拆运派工**；按下列行动项处理并重新决策：')
        for action in checklist['required_actions']:
            out.append(f'  - {action}')
    out.append('')
    out.append('| 角色 | 姓名 | 签字 | 时间 |')
    out.append('|---|---|---|---|')
    out.append('| 调度（系统定案复核） |  |  |  |')
    out.append('| 住户（拆装同意） |  |  |  |')
    out.append('| 车长/搬运组长 |  |  |  |')
    out.append('')
    out.append('---')
    out.append('*由 liftshare `moving_plan` 依据发布档案与预约上下文自动生成；原因码与排序证据见 `/load-plan` 回执 `moving_checklist`。*')
    return '\n'.join(out) + '\n'
