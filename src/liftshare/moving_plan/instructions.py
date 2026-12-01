"""把规划结果翻译成现场能照着干的中文工序。"""


def minutes(seconds):
    return round(seconds / 60, 1)


def whole_steps(line, window_start, window_stop, window_seconds, load_order):
    rec = line.record
    dims = rec.dimensions
    collect = str(dims.get('collection_code', rec.key))
    elevator = int(dims.get('lift_width_cm', 0) or 0)
    pass_cm = line.whole.pass_cm
    door_cm = getattr(line, 'door_cm', 0)
    work = line.whole.work_seconds
    return (
        f'第{load_order}车装位｜{collect}《{rec.label}》按整件整搬：到场先核对收集码 {collect} 与家具标签，确认件数与外观。',
        f'通道核验：整件控制过边 {pass_cm}cm，电梯可用宽 {elevator}cm、车辆门宽 {door_cm}cm，'
        f'{"均可通过" if pass_cm <= min(elevator or 10**9, door_cm) else "不可通过，禁止硬抬"}；转角处预留回转空间。',
        f'防护与搬运：按档案要求配齐毛毯/护角（{ "、".join(sorted(set(dims.get("handles", [])))) or "常规防护" }），'
        f'两人以上协同，重件靠近车头隔板固定，避免挤压。',
        f'工时预算：本件整搬约 {work} 秒（约 {minutes(work)} 分钟）；本趟预约上门时段 '
        f'{window_start}–{window_stop} 共 {window_seconds} 秒（约 {minutes(window_seconds)} 分钟），按清单顺序作业。',
    )


def knock_steps(line, window_start, window_stop, window_seconds, total_work, load_order):
    rec = line.record
    spec = line.spec
    collect = str(rec.dimensions.get('collection_code', rec.key))
    elevator = int(rec.dimensions.get('lift_width_cm', 0) or 0)
    door_cm = getattr(line, 'door_cm', 0)
    consent_source = getattr(line, 'consent_source', '住户授权')
    parts = spec.parts
    manifest = '、'.join(f'{part.name}×{part.quantity}' for part in parts)
    work = line.knock.work_seconds
    return (
        f'第{load_order}车装位｜{collect}《{rec.label}》按拆运作业：开工前核验住户拆装同意（来源：{consent_source}）；'
        f'未见到同意记录不得拆卸、不得派拆工。',
        f'按部件清单拆卸并编号：{manifest}；螺丝、铰链、拉手等五金全部装入同一配件袋，'
        f'袋面写明 {collect}/{rec.key}，随本柜同行，不得散落或混装他单。',
        f'过梯核验：整套共 {spec.part_count} 个部件/配件，最大过闸边 {spec.max_pass_cm}cm，'
        f'须逐件 ≤ 电梯宽 {elevator}cm 且 ≤ 车辆门宽 {door_cm}cm；任一件不达标立即停止拆运方案并转人工。',
        f'同车约束：拆后部件整套清点齐全后，同批过电梯、全部装上同一辆车（{getattr(line, "vehicle_id", "shared-vehicle")}）；'
        f'本套合计 {spec.volume_l}L、{spec.mass_kg}kg，与同车其他货物合并计容量，容量不足即放弃拆运。',
        f'工时预算：拆卸 {spec.take_down_seconds}s + 复原 {spec.assemble_seconds}s + 搬运 {work - spec.take_down_seconds - spec.assemble_seconds}s '
        f'= 本件 {work}s（约 {minutes(work)} 分钟）；本趟合计上门作业 {total_work}s，'
        f'须 ≤ 预约时段 {window_seconds}s（约 {minutes(window_seconds)} 分钟），超时不得签发。',
        f'装车与交接：重面板/侧板靠下靠内码放，配件袋固定在柜体部件旁；到站按清单逐件清点，'
        f'需要复原的按编号装回并请站点签收。',
    )


def required_actions_for(reasons):
    actions = []
    if 'disassembly-consent-required' in reasons or 'resident-consent-not-granted' in reasons:
        actions.append('取得住户对该家具拆卸/复原的明确同意（请求 context.resident_consent=true 或 consent 映射/名单）后重新签发清单；在此之前只允许整搬。')
    if 'part-cannot-pass-elevator' in reasons or 'whole-cannot-pass-elevator' in reasons:
        actions.append('实测电梯门洞与部件最大边，更换更窄通道/更小车型，或改为不拆的可行搬法；不满足不得进场。')
    if 'part-cannot-pass-vehicle-door' in reasons or 'whole-cannot-pass-vehicle-door' in reasons:
        actions.append('核对车辆门宽与货物控制边，换宽门车辆或调整包装朝向。')
    if 'same-vehicle-capacity-exceeded' in reasons or 'vehicle-volume-insufficient' in reasons or 'vehicle-mass-insufficient' in reasons:
        actions.append('容量不足：减少同车捎带件、换更大容量车辆或分车运输；拆运部件必须整套同车，不得拆分到多车。')
    if 'on-site-window-exceeded' in reasons:
        actions.append('拆装加搬运超出约定上门时段：改约更长时段、减少拆换工序或改用整搬；时段内无法完成不得签这套搬法。')
    if 'invalid-disassembly-manifest' in reasons:
        actions.append('补全合法的拆运部件清单（名称/数量/体积/质量/过边尺寸）后再规划。')
    if 'active-withdrawal' in reasons:
        actions.append('该记录处于调度暂存/管控窗口，按 hold 指令撤出本趟。')
    if 'pickup-requires-measured-dimensions' in reasons:
        actions.append('补全家具实测体积、质量与通道尺寸。')
    if not actions:
        actions.append('转调度员人工核对现场条件后再签发。')
    return tuple(dict.fromkeys(actions))
