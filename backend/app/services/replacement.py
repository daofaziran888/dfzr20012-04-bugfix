"""修正建议领域服务：采纳建议后触发审批流程，审批通过后触发签章。

并存风险的修正建议只针对经证实共同适用的违约情形生成择一方案，
采纳前再次校验证据快照，并保证同一条建议只流转一次审批。
"""

from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.coexistence import validate_snapshot
from app.store import store


class ReplacementService(BaseModuleService):
    MODULE = "replacement"
    ENTITY = "建议条目"
    OPERATION_TERM = "采纳建议"
    LIST_FIELDS = [
        "原文摘录", "风险说明", "修正方案", "增补条款", "适用情形", "可采纳条件",
        "证据原文", "原文版本", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["原文摘录", "风险说明", "修正方案"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"采纳建议": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """采纳建议后自动创建审批节点。"""
        if action == "采纳建议":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("_coexistence"):
                reason = validate_snapshot(
                    entry.get("_evidence", []), str(entry.get("_trigger", "")))
                if reason:
                    return None, f"并存建议未通过证据核验：{reason}"
            if entry.get("status") == "已确认":
                # 同一条建议只派发一次审批。
                return None, f"建议 {entry.get('登记编号', entry_id)} 已采纳，不能重复采纳"

        with store.edit(self.MODULE):
            entry, msg = super()._run_action(entry_id, action)
        # 在 edit 上下文外创建跨模块记录
        if entry and action == "采纳建议":
            self._create_approval_node(entry)
        return entry, msg

    def _create_approval_node(self, replacement: dict[str, Any]) -> None:
        """为采纳的修正建议创建审批节点到审批流程模块。"""
        with store.edit("approval"):
            approval_rows = store.rows("approval")
            for row in approval_rows:
                if row.get("_replacement_id") == replacement.get("id"):
                    return
            max_id = max((int(row.get("id", 0)) for row in approval_rows), default=0) + 1

            approval_record = {
                "id": max_id,
                "审批人": replacement.get("负责人", ""),
                "审批意见": "",
                "审批时间": "",
                "流转状态": "待审批",
                "登记编号": f"APPR-{max_id:04d}",
                "负责人": replacement.get("负责人", ""),
                "生效版本": replacement.get("生效版本", ""),
                "备注说明": (
                    f"修正建议「{replacement.get('登记编号', '')}」已采纳，待审批\n"
                    f"修正方案：{replacement.get('修正方案', '')}"
                    + (f"\n适用情形：{replacement.get('适用情形', '')}"
                       if replacement.get("适用情形") else "")
                ),
                "status": "草稿",
                "pending": True,
                "abnormal": False,
                "_replacement_id": replacement.get("id"),
                "_replacement_code": replacement.get("登记编号", ""),
            }
            approval_rows.append(approval_record)

    def get_suggestions_for_contract(self, contract_name: str) -> list[dict[str, Any]]:
        """获取指定合同的所有修正建议。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if contract_name in str(row.get("原文摘录", ""))
        ]
