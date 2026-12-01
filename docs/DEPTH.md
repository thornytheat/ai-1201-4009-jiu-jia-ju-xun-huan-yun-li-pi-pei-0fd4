# 业务模块与运行边界

## 功能模块

| 模块 | 业务模块 | 功能 | 核心代码 | 单元测试 |
|---|---|---|---|---|
| M1 | pickup_intake | 解析请求、约束与可检索词 | `src/liftshare/pickup_intake/interpretation.py` | `tests/test_pickup_intake.py` |
| M2 | lift_events | 按发布时钟选择当前版本 | `src/liftshare/lift_events/selection.py` | `tests/test_lift_events.py` |
| M3 | vehicle_windows | 编制候选与来源证据 | `src/liftshare/vehicle_windows/ranking_signals.py` | `tests/test_vehicle_windows.py` |
| M4 | lift_capacity | 过滤不符合执行约束的记录 | `src/liftshare/lift_capacity/restrictions.py` | `tests/test_lift_capacity.py` |
| M5 | route_diversity | 择优与明确降级 | `src/liftshare/route_diversity/ordering.py` | `tests/test_route_diversity.py` |
| M6 | loading_sheet | 产出操作回执并汇总 | `src/liftshare/loading_sheet/outcome.py` | `tests/test_loading_sheet.py` |
| M7 | moving_plan | 整搬/拆运裁决与可照干搬运清单 | `src/liftshare/moving_plan/planner.py` | `tests/test_moving_plan.py` |

## 退化边界

| 边界 | 输入 | 风险 | 处理 | 代码位置 | 测试 |
|---|---|---|---|---|---|
| TRAP-45 | 组合字符、全角符号与 Emoji 混排 | 重写前后无法定位原文 | 保留原文 Unicode 区间 | `src/liftshare/pickup_intake/service.py` | `tests/test_pickup_intake.py::TestRequest::test_unicode_offsets` |
| TRAP-42 | 未来记录已到达但还未生效 | 提前参与结果 | 在读视图和候选来源按事件时间裁剪 | `src/liftshare/lift_events/selection.py` | `tests/test_lift_events.py::TestEdition::test_future_record_is_absent_at_query_time` |
| TRAP-26 | 旧游标与新游标竞争发布 | 覆盖当班变更 | 事务内对比游标并拒绝旧写入 | `src/liftshare/lift_events/service.py` | `tests/test_lift_events.py::TestEdition::test_stale_publication_is_rejected` |
| TRAP-54 | 规则或档案切换后复用旧检索结果 | 用旧来源生成新回执 | 当前来源摘要与可见列表共同标识，发布和回滚重算 | `src/liftshare/lift_events/selection.py` | `tests/test_lift_events.py::TestEdition::test_version_replay_restores_old_index` |
| TRAP-43 | 召回源空集 | 除零或误发一个兜底条目 | 明确零覆盖与空召回 | `src/liftshare/vehicle_windows/service.py` | `tests/test_vehicle_windows.py::TestCandidate::test_empty_corpus_remains_defined` |
| TRAP-23 | 临时限制结束时刻 | 相邻窗口被重复禁用 | 使用半开窗口 | `src/liftshare/lift_capacity/contracts.py` | `tests/test_lift_capacity.py::TestGate::test_half_open_control_window` |
| TRAP-19 | 全局和单记录限制同时命中 | 规则顺序改变处理结果 | 统一按阶段过滤并对结果归因 | `src/liftshare/lift_capacity/service.py` | `tests/test_lift_capacity.py::TestGate::test_overlapping_rules_are_order_independent` |
| TRAP-53 | 长短和空查询混合批请求 | 候选统计相互影响 | 独立计算候选和排序证据 | `src/liftshare/loading_sheet/service.py` | `tests/test_loading_sheet.py::TestWorkflow::test_online_and_separate_batch_agree` |

运营员可使用 inspect 查看切换前后的诊断。人工处理、禁售和权限缺失由服务使用同一套查询链路产生。

## M7 搬运方式边界（整搬 / 拆运）

`moving_plan` 在既有六模块之后装配，只读 `LiftOrder`、排序结果、召回候选与发布帧，不改变 M1–M6 的回执字段；`/load-plan` 回执新增 `moving_checklist`（`moving_plan` 为同一对象的别名）。

| 边界 | 输入 | 风险 | 处理 | 代码位置 | 测试 |
|---|---|---|---|---|---|
| M7-A 越权派拆 | 请求无住户同意、档案要求 `consent_required` | 系统替住户决定拆卸、越权派工 | 拆运判为不可用；只定整搬；整件也不可行时进 `blocked_lines` 并给行动项，不生成拆卸工序 | `moving_plan/contracts.py::Consent`、`moving_plan/planner.py` | `test_moving_plan.py::TestMovingPlanRules::test_without_consent_no_disassembly_is_dispatched`、`test_consent_missing_and_whole_blocked_goes_manual_with_actions` |
| M7-B 整套过梯/同车 | `meta.disassembly.parts` 与车辆/电梯尺寸 | 单件过不了电梯、部件散装多车、容量不足 | 逐件核对 `pass_cm ≤ lift_width_cm` 与 `door_width_cm`；整套体积质量与同车货物合并校验，失败即拒绝拆运并归因 | `moving_plan/planner.py::evaluate_knock`、`_plan_gate` | `test_part_too_wide_for_elevator_rejects_knock`、`test_knock_capacity_shortage_rejects_knock_and_keeps_whole` |
| M7-C 上门时段 | `context.window` 与各搬法工时 | 拆装加搬运超时仍签单 | 汇总拆卸+复原+搬运与全车工时，超过时段拒绝该搬法；整搬也超时则清单 `manual-review` | `moving_plan/contracts.py::appointment_window`、`DisassemblySpec.knockdown_work_seconds` | `test_knock_time_overflow_rejects_knock` |
| M7-D 系统定案 | 两法均可行且赶时段 | 人工随意选法、或拆运无谓增加工时 | 确定性比较：拆运仅在带来 ≥`min_extra_items_to_switch` 件小件增益或挽救整件超载时采用，否则整搬；裁决码与对比证据写入 `system_decision.cabinet_choices` | `moving_plan/planner.py::build_checklist` | `test_knock_frees_capacity_and_system_picks_disassembly`、`test_knock_rescue_overload_rationale`、`test_plan_is_deterministic` |
| M7-E 清单可照干 | 裁决结果 | 只有状态码没有现场动作 | 输出按装车序的中文 `work_steps`、部件清单表、发车硬检查与签发栏；`render.render_markdown` 生成工单 | `moving_plan/instructions.py`、`moving_plan/render.py` | `TestMovingPlanIntegration::test_consent_package_end_to_end_emits_signed_checklist` |

样例工作包 `sample_data/moving_checklist.json`（已同意、`trip-wardrobe` 拆运、四件小件整搬）生成的工单见 `docs/moving-checklist.md`；默认演示档案 `sample_data/salvage_pickups.json` 中 `lift-9` 大柜在无同意且当前小车容量不足时被正确阻塞，演示拒绝路径。
