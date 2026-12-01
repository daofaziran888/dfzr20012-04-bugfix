"""条款扫描领域服务：集成规则引擎，扫描合同时自动关联风险记录和审查规则。

扫描输入是合同全文；服务按条文解析，逐条执行关键词规则，并把「违约金与定金并存」
交给 coexistence 模块按违约情形核验。只有经核实的并存才写入风险记录。
"""

from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.services.coexistence import (
    analyze_contract,
    coexistence_findings,
    parse_contract_text,
    source_digest,
    version_label,
)
from app.services.rule_engine import (
    calculate_overall_risk,
    get_coexistence_rule,
    get_enabled_rules,
    scan_clause,
)
from app.store import store


class ClauseScannerService(BaseModuleService):
    MODULE = "clause_scanner"
    ENTITY = "扫描报告"
    OPERATION_TERM = "确认扫描"
    LIST_FIELDS = [
        "被扫合同", "扫描范围", "扫描结果", "附件材料", "附件状态", "风险等级",
        "并存风险", "待核实事项", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["被扫合同", "扫描范围", "扫描结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认扫描": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ---------------------------------------------------------------- 写入
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记扫描报告；同源报告再次提交视为恢复原扫描，不新建重复报告。"""
        new_findings: list[dict[str, Any]] = []
        with store.edit(self.MODULE):
            entry, missing = self._create_entry(values)
            if entry is not None:
                new_findings = [
                    f for f in entry.get("_analysis", {}).get("findings", [])
                    if f.get("_append")
                ]
        if entry is not None and new_findings:
            self._auto_create_risk_entries(
                str(entry.get("被扫合同", "")), int(entry.get("id", 0)), new_findings)
        return entry, missing

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        contract_name = str(values.get("被扫合同", "")).strip()
        contract_text = str(values.get("扫描结果", "")).strip()
        appendix_text = str(values.get("附件材料", "")).strip()
        contract_version = version_label("合同正文", contract_text)

        existing = self._find_same_source(contract_name, contract_version)
        if existing is not None:
            return self._rescan(existing, values), []

        rows = store.rows(self.MODULE)
        entry = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "被扫合同": contract_name,
            "扫描范围": values.get("扫描范围"),
            "扫描结果": "",
            "附件材料": values.get("附件材料"),
            "附件状态": "",
            "风险等级": "无风险",
            "并存风险": "",
            "待核实事项": "",
            "登记编号": "",
            "负责人": values.get("负责人") or "系统自动",
            "生效版本": values.get("生效版本") or "",
            "备注说明": values.get("备注说明"),
            "status": self.STATUS_ORDER[0],
            "pending": True,
            "abnormal": False,
        }
        entry["登记编号"] = f"CLAU-{entry['id']:04d}"
        entry["生效版本"] = entry["生效版本"] or f"scan-{entry['id']}"
        self._apply_scan(entry, contract_text, appendix_text)
        rows.append(entry)
        return entry, []

    def _find_same_source(self, contract_name: str, contract_version: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("status") == "已撤回":
                continue
            if (row.get("被扫合同") == contract_name
                    and row.get("_contract_version") == contract_version):
                return row
        return None

    def _rescan(self, entry: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        """恢复原扫描：沿用原报告编号，只追加本次新核实且此前不存在的风险。"""
        entry["扫描范围"] = values.get("扫描范围") or entry.get("扫描范围")
        entry["附件材料"] = values.get("附件材料") or entry.get("附件材料")
        self._apply_scan(
            entry,
            str(entry.get("_contract_text", "")),
            str(values.get("附件材料") or entry.get("附件材料") or ""),
            rescan=True,
        )
        return entry

    # ---------------------------------------------------------------- 扫描
    def _apply_scan(
        self,
        entry: dict[str, Any],
        contract_text: str,
        appendix_text: str,
        rescan: bool = False,
    ) -> None:
        contract_name = str(entry.get("被扫合同", ""))
        contract_version = version_label("合同正文", contract_text)
        parsed = parse_contract_text(contract_text)
        if appendix_text:
            # 补交的附件材料优先于合同正文中可能残留的附件段落：
            # 附件更正后以最新提交版本为准，历史风险记录保留旧版本快照。
            extra = parse_contract_text(appendix_text)
            for ref, payload in extra.get("appendixes", {}).items():
                parsed["appendixes"][ref] = payload

        analysis = analyze_contract(parsed["articles"], parsed["appendixes"])

        # 关键词规则：排除并存规则；合同正文和已提交附件一起扫描。
        keyword_text = contract_text
        if appendix_text:
            keyword_text = f"{contract_text}\n{appendix_text}"
        keyword_findings = scan_clause(keyword_text)

        coexistence_rule = get_coexistence_rule()
        coexistence = (
            coexistence_findings(analysis, coexistence_rule) if coexistence_rule else []
        )

        # 去重键：已登记的风险不再重复派发。历史已确认的证据保持当时的快照，
        # 不被后续附件更正覆盖；恢复扫描只追加真正新增且经核实的风险。
        existing_keys: set[str] = set()
        for row in store.rows("risk_entry"):
            for field in ("_finding_key", "_coexistence_key"):
                if row.get(field):
                    existing_keys.add(str(row[field]))
        findings: list[dict[str, Any]] = []
        for finding in coexistence + keyword_findings:
            if finding.get("hit_level") == "coexistence_verified":
                key = self._coexistence_key(contract_name, finding)
            else:
                excerpt = (finding.get("matched_excerpts") or [""])[0]
                key = f"{contract_name}|kw|{finding.get('rule_id', '')}|{excerpt}"
            already = key in existing_keys
            if not already:
                existing_keys.add(key)
            findings.append({
                **finding,
                "_append": not already,
                "_key": key,
            })

        risk_summary = calculate_overall_risk(findings)
        confirmed_items = analysis.get("confirmed", [])
        pending_items = analysis.get("pending", [])

        entry["扫描结果"] = f"共发现{len(findings)}项风险"
        entry["风险等级"] = risk_summary["overall_risk"]
        entry["并存风险"] = self._format_confirmed(confirmed_items)
        entry["待核实事项"] = self._format_pending(pending_items)
        entry["附件状态"] = self._format_appendix_state(analysis.get("articles", []))
        entry["备注说明"] = (
            f"扫描完成：高风险{risk_summary['high_count']}项、"
            f"中风险{risk_summary['medium_count']}项、低风险{risk_summary['low_count']}项"
        )
        entry["_contract_text"] = contract_text
        entry["_contract_version"] = contract_version
        entry["_appendix_version"] = (
            version_label("附件材料", appendix_text) if appendix_text else ""
        )
        entry["_analysis"] = {
            "findings": findings,
            "articles": analysis.get("articles", []),
            "confirmed": confirmed_items,
            "pending": pending_items,
        }
        if findings:
            entry["abnormal"] = any(f["risk_level"] == "高风险" for f in findings)
        if rescan:
            entry.setdefault("_scan_history", []).append({
                "contract_version": contract_version,
                "appendix_version": entry["_appendix_version"],
                "confirmed_count": len(confirmed_items),
                "pending_count": len(pending_items),
            })

    @staticmethod
    def _coexistence_key(contract_name: str, finding: dict[str, Any]) -> str:
        return "|".join([
            contract_name,
            str(finding.get("article", "")),
            str(finding.get("trigger", "")),
            str(finding.get("rule_id", "")),
        ])

    @staticmethod
    def _format_confirmed(items: list[dict[str, Any]]) -> str:
        if not items:
            return "无"
        parts = []
        for item in items:
            versions = "、".join(
                f"{key}:{value}" for key, value in item.get("source_versions", {}).items()
            )
            parts.append(f"{item['title']}（{item['trigger']}；{versions}）")
        return "；".join(parts)

    @staticmethod
    def _format_appendix_state(articles: list[dict[str, Any]]) -> str:
        parts = []
        for article in articles:
            if article.get("appendix_ref"):
                parts.append(
                    f"{article['title']}→附件{article['appendix_ref']}：{article['appendix_state']}")
        return "；".join(parts) or "未引用附件"

    @staticmethod
    def _format_pending(items: list[dict[str, Any]]) -> str:
        if not items:
            return "无"
        return "；".join(f"{item['title']}：{item['reason']}" for item in items)

    # ---------------------------------------------------------------- 对外
    def retry_scan(self, entry_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """附件补交后重试原扫描：沿用原报告编号，只追加新核实且此前不存在的风险。

        若用户补交时同时更正了合同正文，则以更正后的正文重新核验，
        但历史已确认的风险记录保留登记当时的证据快照。
        """
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"扫描报告 {entry_id} 不存在或已归档"
            if entry.get("status") == "已撤回":
                return None, "已撤回的扫描报告不能重试"
            new_body = str(values.get("扫描结果") or "").strip()
            if new_body:
                entry["_contract_text"] = new_body
            appendix_text = str(
                values.get("附件材料") if values.get("附件材料") is not None
                else entry.get("附件材料") or ""
            ).strip()
            entry["附件材料"] = appendix_text
            if values.get("扫描范围"):
                entry["扫描范围"] = values.get("扫描范围")
            entry["_retried"] = int(entry.get("_retried", 0)) + 1
            self._apply_scan(
                entry,
                str(entry.get("_contract_text", "")),
                appendix_text,
                rescan=True,
            )
            findings = entry.get("_analysis", {}).get("findings", [])
            new_findings = [f for f in findings if f.get("_append")]
        if new_findings:
            self._auto_create_risk_entries(
                str(entry.get("被扫合同", "")), int(entry.get("id", 0)), new_findings)
            message = f"扫描报告 {entry.get('登记编号', '')} 已重试，追加新风险 {len(new_findings)} 项"
        else:
            message = f"扫描报告 {entry.get('登记编号', '')} 已重试，未发现新增且核实的风险"
        return entry, message

    def scan_contract(
        self,
        contract_name: str,
        clause_text: str,
        appendix_text: str | None = None,
    ) -> dict[str, Any]:
        """对指定合同执行条款扫描，返回扫描结果和风险发现。"""
        values = {
            "被扫合同": contract_name,
            "扫描范围": "全部条款",
            "扫描结果": clause_text,
            "附件材料": appendix_text or "",
        }
        entry, missing = self.create_entry(values)
        entry = entry or {}
        scan_id = entry.get("id", 0)
        stored = entry.get("_analysis", {})
        findings = [
            f for f in stored.get("findings", [])
            if f.get("hit_level") == "coexistence_verified"
        ] + [
            f for f in stored.get("findings", [])
            if f.get("hit_level") != "coexistence_verified"
        ]
        return {
            "scan_id": scan_id,
            "contract_name": contract_name,
            "risk_summary": calculate_overall_risk(findings),
            "findings_count": len(findings),
            "findings": findings,
            "pending": stored.get("pending", []),
            "enabled_rules_count": len(get_enabled_rules()),
        }

    def _auto_create_risk_entries(
        self, contract_name: str, scan_id: int, findings: list[dict[str, Any]]
    ) -> None:
        """把本次新核实的并存风险写入风险记录；已存在的情形不再重复登记。"""
        with store.edit("risk_entry"):
            risk_rows = store.rows("risk_entry")
            max_id = max((int(row.get("id", 0)) for row in risk_rows), default=0)
            existing_keys = {
                row.get("_coexistence_key") for row in risk_rows if row.get("_coexistence_key")
            }

            for finding in findings:
                if not finding.get("_append"):
                    continue
                key = finding.get("_key") or self._coexistence_key(contract_name, finding)
                if key in existing_keys:
                    continue
                existing_keys.add(key)
                max_id += 1
                article = str(finding.get("article", ""))
                evidence = finding.get("evidence", [])
                excerpts = " ／ ".join(
                    f"「{item.get('excerpt', '')}」" for item in evidence
                )
                versions = "；".join(
                    f"{key_}:{value}"
                    for key_, value in (finding.get("source_versions") or {}).items()
                )
                risk_rows.append({
                    "id": max_id,
                    "风险类型": finding["rule_name"],
                    "涉及条款": (
                        f"{contract_name}｜{article}" if article else contract_name
                    ),
                    "严重程度": finding["risk_level"],
                    "处置状态": "待处置",
                    "并存情形": f"{finding.get('trigger', '')}（{article}）",
                    "证据原文": excerpts,
                    "原文版本": versions,
                    "登记编号": f"RISK-{max_id:04d}",
                    "负责人": "系统自动",
                    "生效版本": f"scan-{scan_id}",
                    "备注说明": (
                        f"经核实：{finding.get('trigger', '')}违约情形下违约金与定金共同适用"
                    ),
                    "status": "草稿",
                    "pending": True,
                    "abnormal": finding["risk_level"] == "高风险",
                    "_scan_id": scan_id,
                    "_rule_id": finding["rule_id"],
                    "_resolution": finding["resolution"],
                    "_coexistence": finding.get("hit_level") == "coexistence_verified",
                    "_coexistence_key": (
                        key if finding.get("hit_level") == "coexistence_verified" else ""
                    ),
                    "_finding_key": (
                        key if finding.get("hit_level") != "coexistence_verified" else ""
                    ),
                    "_article": article,
                    "_trigger": finding.get("trigger", ""),
                    "_evidence": evidence,
                    "_source_versions": finding.get("source_versions", {}),
                    "_appendix_state": finding.get("appendix_state", ""),
                })
