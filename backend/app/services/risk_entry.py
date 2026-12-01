"""风险记录领域服务：接收扫描结果、触发修正建议生成、支持按合同和风险等级查询。

并存风险的登记必须先确认两项救济在同一违约情形下共同适用，并能返回两处原文；
登记时冻结当时的证据与原文版本，后续附件更正不影响历史记录。
"""

from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.coexistence import validate_snapshot
from app.store import store


def evidence_text(evidence: list[dict[str, Any]]) -> str:
    """把证据整理成可复核文本：救济、原文、来源与版本逐项列出。"""
    lines = []
    for item in evidence:
        lines.append(
            f"[{item.get('relief', '')}] {item.get('excerpt', '')}"
            f"（{item.get('source_ref', '')} / {item.get('source_version', '')}）"
        )
    return "\n".join(lines)


class RiskEntryService(BaseModuleService):
    MODULE = "risk_entry"
    ENTITY = "风险条目"
    OPERATION_TERM = "登记风险"
    LIST_FIELDS = [
        "风险类型", "涉及条款", "严重程度", "处置状态", "并存情形",
        "证据原文", "原文版本", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["风险类型", "涉及条款", "严重程度"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记风险": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def query_by_contract(self, contract_name: str) -> list[dict[str, Any]]:
        """按合同名称查询关联的所有风险记录。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if contract_name in str(row.get("涉及条款", ""))
        ]

    def query_by_risk_level(self, risk_level: str) -> list[dict[str, Any]]:
        """按风险等级查询风险记录。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if row.get("严重程度") == risk_level
        ]

    def get_risk_statistics(self) -> dict[str, Any]:
        """返回风险统计汇总：按等级和处置状态分组。"""
        rows = store.rows(self.MODULE)
        by_level = {"高风险": 0, "中风险": 0, "低风险": 0}
        by_disposal: dict[str, int] = {}
        for row in rows:
            level = row.get("严重程度", "")
            if level in by_level:
                by_level[level] += 1
            disposal = row.get("处置状态", "未处置")
            by_disposal[disposal] = by_disposal.get(disposal, 0) + 1

        return {
            "total": len(rows),
            "by_level": by_level,
            "by_disposal": by_disposal,
            "pending": sum(1 for row in rows if row.get("pending")),
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """重写以支持在 edit 上下文外执行跨模块操作。"""
        with store.edit(self.MODULE):
            entry, msg = self._run_action(entry_id, action)
        # 在 edit 上下文外创建跨模块记录
        if entry and action == "登记风险":
            self._create_replacement_suggestion(entry)
        return entry, msg

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """并存风险在登记前再核验一次证据快照，证据不足不允许登记为已确认。"""
        if action != "登记风险":
            return super()._run_action(entry_id, action)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("_coexistence"):
            reason = validate_snapshot(
                entry.get("_evidence", []), str(entry.get("_trigger", "")))
            if reason:
                return None, f"并存风险未通过证据核验：{reason}"
            self._freeze_snapshot(entry)
        return super()._run_action(entry_id, action)

    @staticmethod
    def _freeze_snapshot(entry: dict[str, Any]) -> None:
        entry["证据原文"] = evidence_text(entry.get("_evidence", []))
        entry["原文版本"] = "；".join(
            f"{key}:{value}"
            for key, value in (entry.get("_source_versions") or {}).items()
        )
        entry["_snapshot"] = [dict(item) for item in entry.get("_evidence", [])]

    def _create_replacement_suggestion(self, risk_entry: dict[str, Any]) -> None:
        """根据风险记录生成修正建议。

        并存风险只生成择一建议，并在建议中保留两处证据原文和各自的原文版本；
        同一风险已登记过建议时不再重复派发。
        """
        with store.edit("replacement"):
            repl_rows = store.rows("replacement")
            for row in repl_rows:
                if row.get("_risk_id") == risk_entry.get("id"):
                    return
            if risk_entry.get("_coexistence_key"):
                for row in repl_rows:
                    if row.get("_coexistence_key") == risk_entry.get("_coexistence_key"):
                        return

            max_id = max((int(row.get("id", 0)) for row in repl_rows), default=0) + 1
            resolution = risk_entry.get("_resolution", "")
            note = risk_entry.get("备注说明", "")
            evidence = risk_entry.get("_evidence", [])
            versions = "；".join(
                f"{key}:{value}"
                for key, value in (risk_entry.get("_source_versions") or {}).items()
            )
            common = {
                "id": max_id,
                "登记编号": f"REPL-{max_id:04d}",
                "负责人": risk_entry.get("负责人", "系统自动"),
                "生效版本": risk_entry.get("生效版本", ""),
                "备注说明": (
                    f"基于风险记录 {risk_entry.get('登记编号', '')} 自动生成\n{note}"
                ),
                "status": "草稿",
                "pending": True,
                "abnormal": risk_entry.get("严重程度") == "高风险",
                "_risk_id": risk_entry.get("id"),
                "_linked_risk": risk_entry.get("登记编号", ""),
            }

            if risk_entry.get("_coexistence"):
                trigger = risk_entry.get("_trigger", "")
                article = risk_entry.get("_article", "")
                repl_record = {
                    **common,
                    "原文摘录": evidence_text(evidence),
                    "风险说明": (
                        f"风险类型：{risk_entry.get('风险类型', '')}；"
                        f"违约情形：{trigger}；两项救济在同一违约情形下共同适用"
                    ),
                    "修正方案": resolution or "明确违约金与定金的择一适用",
                    "增补条款": (
                        f"就「{trigger}」违约情形，违约金与定金由当事人择一适用，"
                        f"不得同时主张"
                    ),
                    "适用情形": f"{trigger}（{article}）",
                    "可采纳条件": (
                        f"仅当{article}在{trigger}违约情形下经核实共同适用两项救济时采纳；"
                        f"两项救济分属不同义务或明确择一均不适用"
                    ),
                    "证据原文": evidence_text(evidence),
                    "原文版本": versions,
                    "_relation": "conflict",
                    "_coexistence": True,
                    "_coexistence_key": risk_entry.get("_coexistence_key", ""),
                    "_trigger": trigger,
                    "_article": article,
                    "_evidence": evidence,
                    "_source_versions": risk_entry.get("_source_versions", {}),
                }
            else:
                repl_record = {
                    **common,
                    "原文摘录": str(risk_entry.get("涉及条款", "")),
                    "风险说明": (
                        f"风险类型：{risk_entry.get('风险类型', '')}，"
                        f"严重程度：{risk_entry.get('严重程度', '')}"
                    ),
                    "修正方案": resolution or "请根据风险提示调整相关条款",
                    "增补条款": "",
                    "适用情形": "",
                    "可采纳条件": "",
                    "证据原文": "",
                    "原文版本": "",
                    "_relation": "normal",
                }
            repl_rows.append(repl_record)
