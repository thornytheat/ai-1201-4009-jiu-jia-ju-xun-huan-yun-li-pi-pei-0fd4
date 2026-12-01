"""M7 搬运清单公共入口。

典型调用链（与既有模块一致，由 engine.SearchSession.document 装配）::

    checklist = build_moving_checklist(query, ranking, offers, source, frame)

返回可 JSON 序列化的清单字典：``status`` 为 ``ready-to-execute`` 或
``manual-review``；``lines`` 给出每件家具的 ``whole``/``disassembled`` 定案、
部件清单、硬闸门证据与中文工序。
"""
from .planner import build_checklist


def build_moving_checklist(query, selection, offers, source, frame):
    return build_checklist(query, selection, offers, source, frame)


__all__ = ['build_moving_checklist', 'build_checklist']
