"""测试故障注入缝：仅夹具使用，业务代码默认关闭。

收口推进提交前若 ARM_A_FAULT.before_close_commit 为真，则抛错，
用来验证单据/灯/角色三者在同一事务内整体回滚、服役态不脏。
"""
from __future__ import annotations


class _FaultSwitch:
    def __init__(self) -> None:
        self.before_close_commit = False
        self.before_create_commit = False


ARM_A_FAULT = _FaultSwitch()


class InjectedFault(RuntimeError):
    pass
