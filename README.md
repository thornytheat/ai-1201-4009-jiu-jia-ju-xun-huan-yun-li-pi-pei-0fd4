> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 旧家具循环运力匹配

家具再利用站点调度员处理再利用家具的搬运委托和电梯限制。服务产出带家具装车顺序的同路回收清单，并在 `moving_checklist` 中给出每件家具“整搬 / 拆运”的系统定案与可照做的中文工序。
[请求与发布契约](docs/SPEC.md) · [规则和退化场景](docs/DEPTH.md) · [搬运清单样例（已签发）](docs/moving-checklist.md) · [拒绝路径样例（待同意/容量不足）](docs/moving-checklist-blocked.md)

## 本地演示

```sh
PYTHONPATH=src python3 -m liftshare.cli demo
python3 -m unittest
```

演示在临时数据库中执行正常决策、业务变更、退化决策与回滚。`diagnostics` 包含来源版本、过滤原因和排序证据。

## 搬运清单（整搬 / 拆运）

查询不再只按家具整件大小估算。`moving_plan`（M7）对本趟每件家具比较两种搬法：

- **整搬**：按整件实测过边核对电梯与车门，工时为整件搬运工时；大柜整搬省上门工时。
- **拆运**：读取档案 `meta.disassembly.parts` 部件清单，逐件核对过电梯/车门，按整套体积、质量与同车货物合并计容量，并计入拆卸+复原+搬运工时。

硬规则（任一不满足即拒绝该搬法，清单转 `manual-review`，绝不越权派拆工）：

1. 拆运必须有住户同意：请求 `context.resident_consent=true`、`context.consent` 为 `{id: true}` 映射或 id 列表；无同意时只允许整搬，整件也不可行则家具进入 `blocked_lines`。
2. 拆运部件必须**整套过电梯**且与同车其他货物装上**同一辆车**；合并体积/质量超过 `vehicle_volume`/`vehicle_mass` 即拒绝拆运。
3. 拆装加搬运总工时超过 `context.window` 约定的上门时段，该搬法不能签发。
4. 两种搬法都赶得上预约时段时由系统定案：拆运仅在能腾出容量、多捎小件（或挽救整件超载）时采用，否则选整搬省工时；裁决证据见回执 `moving_checklist.system_decision`。

生成一份可打印、可打勾的中文清单（工作包 `sample_data/moving_checklist.json` 为“已获同意、大柜拆运、四件小件整搬”的完整样例）：

```sh
PYTHONPATH=src .venv/bin/python -m liftshare.cli checklist \
  --sample sample_data/moving_checklist.json > docs/moving-checklist.md
# 或直接运行脚本（同时打印定案摘要并写文件）：
.venv/bin/python scripts/render_moving_checklist.py
```

`POST /load-plan` 回执在原有 `items`（整件装车单）之外新增 `moving_checklist`（别名 `moving_plan`），含 `status`、`lines`（模式/部件表/闸门证据/中文 `work_steps`）、`blocked_lines`、`reason_codes` 与 `required_actions`。

## HTTP 服务

```sh
docker compose up -d --build --wait
curl http://127.0.0.1:18218/healthz
curl http://127.0.0.1:18218/routes
```

Compose 使用固定时钟的演示档案，端口只绑定本机。演示请求和变更数据位于 `sample_data/salvage_pickups.json`。
决策端点是 `POST /load-plan`。在本地演示中可用 `Authorization: Bearer field-demo-local`。
接入真实数据时直接启动 `python3 -m liftshare.api --db state/decisions.sqlite`，通过环境变量配置运营端与读取端身份，按《请求与发布契约》导入档案。

## 连续操作

`cli seed` 写入初始示例，`cli publish FILE` 发布增量，`cli versions` 查看切换历史。
`cli load-plan FILE` 执行在线决策，`cli inspect FILE` 查看分模块证据，`cli rollback FILE` 恢复历史快照。
`FILE` 支持 `-` 作为标准输入。CLI 命令通过 `PYTHONPATH=src python3 -m liftshare.cli` 调用。
