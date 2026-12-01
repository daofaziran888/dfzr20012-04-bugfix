"""审查规则领域服务：管理审查规则配置，提供规则导入导出、启用禁用和扫描联动。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.rule_engine import RULES, get_enabled_rules
from app.store import store


class RuleSetService(BaseModuleService):
    MODULE = "rule_set"
    ENTITY = "规则"
    OPERATION_TERM = "启用规则"
    LIST_FIELDS = ["规则名称", "适用情形", "触发条件", "建议方案", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["规则名称", "适用情形", "触发条件"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"启用规则": "已确认", "确认启用": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def import_builtin_rules(self) -> dict[str, Any]:
        """将内置规则引擎中的规则导入到审查规则模块。"""
        with store.edit(self.MODULE):
            existing = store.rows(self.MODULE)
            max_id = max((int(row.get("id", 0)) for row in existing), default=0)
            imported_count = 0

            for rule in RULES:
                max_id += 1
                existing.append({
                    "id": max_id,
                    "规则名称": rule["name"],
                    "适用情形": rule["category"],
                    "触发条件": rule.get(
                        "trigger_description", "、".join(rule["keywords"])),
                    "建议方案": rule["suggestion"],
                    "登记编号": f"RULE-{max_id:04d}",
                    "负责人": "系统导入",
                    "生效版本": f"v{rule['id']}",
                    "备注说明": f"风险等级：{rule['risk_level']}，引擎规则ID：{rule['id']}",
                    "status": "已确认" if rule["enabled"] else "草稿",
                    "pending": not rule["enabled"],
                    "abnormal": False,
                })
                imported_count += 1

        return {"imported": imported_count, "total_rules": len(RULES)}

    def get_enabled_rule_names(self) -> list[str]:
        """获取所有已启用规则的名称列表，供扫描引擎参考。"""
        rows = store.rows(self.MODULE)
        return [
            row.get("规则名称", "")
            for row in rows
            if row.get("status") == "已确认" and not row.get("abnormal")
        ]

    def toggle_rule(self, rule_id: int, enabled: bool) -> dict[str, Any] | None:
        """启用或禁用规则。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, rule_id)
            if entry is None:
                return None
            entry["status"] = "已确认" if enabled else "草稿"
            entry["pending"] = not enabled
            # 同步更新引擎中的规则状态
            rule_name = entry.get("规则名称", "")
            for engine_rule in RULES:
                if engine_rule["name"] == rule_name:
                    engine_rule["enabled"] = enabled
                    break
            return entry
