"""合同风险条款审查台 - 业务测试

覆盖：合同→扫描→风险识别→建议生成完整链路、规则匹配有效性、
审批→签章流转、版本比对.
"""
from __future__ import annotations

import os
import pytest

os.environ["WORKBENCH_DB"] = "runtime/test_workbench.sqlite3"

pytestmark = pytest.mark.usefixtures("clean_db")


# ============================================================
# 测试 1：合同→扫描→风险识别→建议生成 完整链路
# ============================================================
def test_full_review_pipeline():
    from app.services.contract import ContractService
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.services.rule_set import RuleSetService
    from app.store import store

    rule_svc = RuleSetService()
    rule_svc.import_builtin_rules()
    enabled = rule_svc.get_enabled_rule_names()
    assert len(enabled) > 10, f"应有>10条规则, 实际{len(enabled)}"

    contract_svc = ContractService()
    entry, missing = contract_svc.create_entry({
        "合同名称": "测试软件外包合同", "签约主体": "测试科技有限公司",
        "合同金额": 500000, "签署日期": "2026-10-01",
    })
    assert entry is not None, f"创建失败: {missing}"
    assert entry["status"] == "草稿"

    updated, msg = contract_svc.run_action(entry["id"], "登记合同")
    assert updated is not None, f"确认失败: {msg}"

    clause = """第1条 违约责任：违约金为合同总额50%赔偿包括直接间接预期利益损失.
第2条 知识产权：归属尚未明确约定.
第3条 保密义务：无限期保密.
第4条 合同解除：甲方可随时单方解除不承担违约责任."""

    scanner = ClauseScannerService()
    result = scanner.scan_contract("测试软件外包合同", clause)
    assert result is not None
    assert result["findings_count"] > 0, f"应发现风险, 实际: {result['findings_count']}"

    risk_svc = RiskEntryService()
    high_risks = risk_svc.query_by_risk_level("高风险")
    assert len(high_risks) >= 1, f"应有高风险记录, 实际: {len(high_risks)}"

    all_risks = risk_svc.query_by_contract("测试软件外包合同")
    assert len(all_risks) > 0, f"应有扫描产生的风险记录, 实际: {len(all_risks)}"

    if all_risks:
        first = all_risks[0]
        updated2, msg2 = risk_svc.run_action(first["id"], "登记风险")
        assert updated2 is not None, f"风险确认失败: {msg2}"
        repl_rows = store.rows("replacement")
        linked = [r for r in repl_rows if r.get("_risk_id") == first["id"]]
        assert len(linked) >= 1, "风险确认应自动生成修正建议"


# ============================================================
# 测试 2-4：关键词匹配
# ============================================================
def test_keyword_match_penalty():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("违约金金额为合同总额的50%")
    penalty = [f for f in findings if "违约金" in f["rule_name"]]
    assert len(penalty) >= 1


def test_keyword_match_ip():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("知识产权归属尚未明确约定")
    ip = [f for f in findings if "知识产权" in f["rule_name"]]
    assert len(ip) >= 1


def test_keyword_match_confidential():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("双方承担无限期保密义务,保密信息包括一切信息")
    conf = [f for f in findings if "保密" in f["rule_name"]]
    assert len(conf) >= 1


# ============================================================
# 测试 5-6：正则模式匹配
# ============================================================
def test_pattern_match_penalty():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("违约金超过合同总金额的百分之三十实际损失难以计算")
    penalty = [f for f in findings if f["rule_id"] == "R001"]
    assert len(penalty) >= 1


def test_pattern_match_unilateral():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("甲方有权根据业务需求随时单方解除本合同")
    uni = [f for f in findings if "解约" in f["rule_name"] or "解除" in f["rule_name"]]
    assert len(uni) >= 1


# ============================================================
# 测试 7：风险等级计算
# ============================================================
def test_risk_level_calculation():
    from app.services.rule_engine import calculate_overall_risk

    findings = [
        {"risk_level": "高风险", "risk_category": "责任条款"},
        {"risk_level": "高风险", "risk_category": "知识产权"},
        {"risk_level": "高风险", "risk_category": "担保条款"},
        {"risk_level": "中风险", "risk_category": "保密条款"},
        {"risk_level": "中风险", "risk_category": "争议解决"},
    ]
    r = calculate_overall_risk(findings)
    assert r["overall_risk"] == "高风险"
    assert r["risk_score"] == 13
    assert r["high_count"] == 3

    f2 = [{"risk_level": "高风险", "risk_category": "责任条款"},
          {"risk_level": "中风险", "risk_category": "保密条款"}]
    assert calculate_overall_risk(f2)["overall_risk"] == "中风险"

    f3 = [{"risk_level": "低风险", "risk_category": "程序条款"}]
    assert calculate_overall_risk(f3)["overall_risk"] == "低风险"

    r4 = calculate_overall_risk([])
    assert r4["overall_risk"] == "无风险"
    assert r4["risk_score"] == 0


# ============================================================
# 测试 8：审批→签章流转
# ============================================================
def test_approval_triggers_stamp():
    from app.services.contract import ContractService
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.services.replacement import ReplacementService
    from app.services.approval import ApprovalService
    from app.services.rule_set import RuleSetService
    from app.store import store

    RuleSetService().import_builtin_rules()
    ContractService().create_entry({
        "合同名称": "审批签章测试合同", "签约主体": "测试公司", "合同金额": 300000,
    })

    scanner = ClauseScannerService()
    scanner.scan_contract("审批签章测试合同",
                          "违约金过高超过总额百分之五十.甲方可随时单方解除合同.")

    risk_svc = RiskEntryService()
    risks = risk_svc.query_by_contract("审批签章测试合同")
    assert len(risks) > 0, f"扫描应产生风险记录, 实际: {len(risks)}"

    risk_svc.run_action(risks[0]["id"], "登记风险")

    repl_rows = store.rows("replacement")
    linked_repl = [r for r in repl_rows if r.get("_risk_id") == risks[0]["id"]]
    assert len(linked_repl) > 0, "应有修正建议"

    repl_svc = ReplacementService()
    repl_svc.run_action(linked_repl[0]["id"], "采纳建议")

    approval_rows = store.rows("approval")
    linked_apvr = [a for a in approval_rows if a.get("_replacement_id") == linked_repl[0]["id"]]
    assert len(linked_apvr) >= 1, "应有审批节点"

    ApprovalService().run_action(linked_apvr[0]["id"], "审批通过")

    stamp_rows = store.rows("stamp")
    linked_stamp = [s for s in stamp_rows if s.get("_approval_id") == linked_apvr[0]["id"]]
    assert len(linked_stamp) >= 1, "应有签章记录"
    assert linked_stamp[0]["签章类型"] == "合同专用章"


# ============================================================
# 测试 9：版本比对
# ============================================================
def test_version_compare():
    from app.services.compare import CompareService
    result = CompareService().compare_contracts(1, 3)
    assert result is not None
    assert "error" not in result
    assert result["diff_count"] > 0
    assert len(result["diffs"]) > 0
    assert result["base_contract"]["id"] == 1
    assert result["compare_contract"]["id"] == 3
    for d in result["diffs"]:
        assert d["base_value"] != d["compare_value"]


# ============================================================
# 测试 10：比对历史
# ============================================================
def test_compare_history():
    from app.services.compare import CompareService
    CompareService().compare_contracts(1, 2)
    history = CompareService().get_compare_history(1)
    assert len(history) >= 1
    assert "合同#1" in str(history[0].get("基准版本", ""))


# ============================================================
# 测试 11：模板→合同创建
# ============================================================
def test_template_to_contract():
    from app.services.template import TemplateService
    tmpl_svc = TemplateService()
    active = tmpl_svc.get_active_templates()
    assert len(active) >= 1, f"应有启用的模板, 实际: {len(active)}"

    contract = tmpl_svc.create_contract_from_template(
        active[0]["id"], "模板测试合同", "模板测试公司", 200000)
    assert contract is not None
    assert contract["status"] == "已确认"


# ============================================================
# 测试 12：规则导入
# ============================================================
def test_rule_import():
    from app.services.rule_set import RuleSetService
    from app.store import store

    rule_svc = RuleSetService()
    with store.edit("rule_set"):
        rows = store.rows("rule_set")
        rows.clear()

    result = rule_svc.import_builtin_rules()
    assert result["imported"] >= 18, f"应导入>=18条, 实际: {result['imported']}"
    assert len(store.rows("rule_set")) >= 18, f"数据库应有>=18条, 实际: {len(store.rows('rule_set'))}"
    enabled = rule_svc.get_enabled_rule_names()
    assert len(enabled) >= 15, f"应有>=15条启用规则, 实际: {len(enabled)}"


# ============================================================
# 测试 13：风险统计
# ============================================================
def test_risk_statistics():
    from app.services.risk_entry import RiskEntryService
    stats = RiskEntryService().get_risk_statistics()
    assert stats["total"] >= 5
    assert stats["by_level"]["高风险"] >= 3
    assert stats["by_level"]["中风险"] >= 1


# ============================================================
# 测试 14：扫描自动创建风险记录
# ============================================================
def test_scan_auto_creates_risk_entries():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.rule_set import RuleSetService
    from app.services.risk_entry import RiskEntryService

    RuleSetService().import_builtin_rules()
    scanner = ClauseScannerService()
    scanner.scan_contract("自动测试合同",
                          "违约金超过百分之五十.知识产权归属未定.甲方可随时单方解除合同.")
    risks = RiskEntryService().query_by_contract("自动测试合同")
    assert len(risks) >= 1, f"扫描应创建风险记录, 实际: {len(risks)}"


# ============================================================
# 测试 15：无风险条款
# ============================================================
def test_no_risk_clause():
    from app.services.rule_engine import scan_clause, calculate_overall_risk
    findings = scan_clause("本合同由甲乙双方自愿签订合同期限为一年.")
    r = calculate_overall_risk(findings)
    assert r["overall_risk"] in ("无风险", "低风险")


# ============================================================
# 测试 16：高风险合同评估
# ============================================================
def test_high_risk_contract_assessment():
    from app.services.rule_engine import scan_clause, calculate_overall_risk
    clause = """第1条:违约金为合同总额50%赔偿全部直接和间接损失.
第2条:知识产权归属尚未明确约定.
第3条:保密义务无限期且范围不限.
第4条:甲方有权随意单方解除合同且不承担责任.
第5条:未要求提供任何形式担保."""
    findings = scan_clause(clause)
    r = calculate_overall_risk(findings)
    assert r["overall_risk"] == "高风险", f"应为高风险, 实际: {r['overall_risk']}"
    assert r["high_count"] >= 3
    assert r["risk_score"] >= 9

# ============================================================
# 测试 17：并存判定不看单一关键词
# ============================================================
def test_coexistence_requires_same_breach_and_joint_terms():
    from app.services.coexistence import analyze_contract, analyze_article

    # 只有违约金、没有定金：不能报并存。
    only_penalty = analyze_article(
        "第7条 迟延交付", "乙方迟延交付的，每逾期一日支付合同总额千分之五的违约金。")
    assert only_penalty["state"] == "无并存风险"
    assert only_penalty["confirmed"] == []

    # 违约金和定金分别落在迟延交付与逾期付款两个义务上：不能报并存。
    split = analyze_article(
        "第9条", "乙方迟延交付的，支付违约金。乙方逾期付款的，定金不予退还。")
    assert split["state"] == "无并存风险"
    assert split["confirmed"] == []

    # 明确择一：不能报并存。
    choose_one = analyze_article(
        "第10条", "因乙方迟延交付，甲方只能主张违约金或者定金。")
    assert choose_one["state"] == "无并存风险"
    assert choose_one["confirmed"] == []

    # 同一违约情形、两项救济、明确共同适用：才成立并存。
    verified = analyze_contract([
        {"title": "第7条 迟延交付",
         "content": "乙方迟延交付的，每逾期一日支付合同总额千分之五的违约金；"
                    "已收取的定金不予退还，违约金与定金同时适用。"},
    ], {})
    assert len(verified["confirmed"]) == 1
    evidence = verified["confirmed"][0]["evidence"]
    reliefs = {item["relief"] for item in evidence}
    assert "违约金" in reliefs and "定金" in reliefs
    assert all(item["excerpt"] and item["source_version"] for item in evidence)


# ============================================================
# 测试 18：附件缺失时只登记待核实，不派发并存风险
# ============================================================
def test_missing_appendix_blocks_coexistence_dispatch():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.store import store

    text = (
        "第7条 迟延交付\n"
        "乙方迟延交付的，每逾期一日支付合同总额千分之五的违约金；已收取的定金不予退还，"
        "违约金与定金同时适用。\n"
        "第8条 提前退出\n"
        "乙方提前退出后支付违约金，具体计算方式见附件二。\n"
    )
    scanner = ClauseScannerService()
    result = scanner.scan_contract("并存测试合同", text)
    coexisting = [f for f in result["findings"] if f.get("hit_level") == "coexistence_verified"]
    assert len(coexisting) == 1, result
    assert coexisting[0]["trigger"] == "迟延交付"
    pending_titles = {item["title"] for item in result["pending"]}
    assert "第8条" in pending_titles

    risks = [r for r in RiskEntryService().query_by_contract("并存测试合同")
             if r.get("_coexistence")]
    assert len(risks) == 1
    assert risks[0]["并存情形"].startswith("迟延交付")
    assert "第8条" not in risks[0]["涉及条款"]

    # 第一次登记：生成唯一一条择一建议，且能返回两处原文。
    risk_svc = RiskEntryService()
    updated, msg = risk_svc.run_action(risks[0]["id"], "登记风险")
    assert updated is not None, msg
    repl = [r for r in store.rows("replacement") if r.get("_risk_id") == risks[0]["id"]]
    assert len(repl) == 1, f"应为一条建议，实际{len(repl)}"
    assert repl[0]["_relation"] == "conflict"
    evidence = repl[0]["_evidence"]
    assert {item["relief"] for item in evidence} >= {"违约金", "定金"}
    assert "REPL-" in repl[0]["登记编号"]

    # 重复登记不会再次派发建议。
    risk_svc.run_action(risks[0]["id"], "登记风险")
    repl_after = [r for r in store.rows("replacement") if r.get("_risk_id") == risks[0]["id"]]
    assert len(repl_after) == 1, f"已登记建议不能重复派发，实际{len(repl_after)}"


# ============================================================
# 测试 19：附件补齐后恢复原扫描，只追加新增且核实过的风险
# ============================================================
def test_appendix_rescan_appends_only_new_verified_risk():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.store import store

    scanner = ClauseScannerService()
    text = (
        "第7条 迟延交付\n"
        "乙方迟延交付的，每逾期一日支付合同总额千分之五的违约金；已收取的定金不予退还，"
        "违约金与定金同时适用。\n"
        "第8条 提前退出\n"
        "乙方提前退出后支付违约金，具体计算方式见附件二。\n"
    )
    first = scanner.scan_contract("附件补充合同", text)
    assert len([f for f in first["findings"]
                if f.get("hit_level") == "coexistence_verified"]) == 1

    appendix = (
        "附件二\n"
        "乙方提前退出后已收取的定金不予退还；违约金按未履行部分总额百分之二十计算，"
        "违约金与定金一并适用。\n"
    )
    second = scanner.scan_contract("附件补充合同", text, appendix)
    assert second["scan_id"] == first["scan_id"], "恢复原扫描应沿用原报告"
    assert second["findings_count"] >= 1
    new_items = [f for f in second["findings"] if f.get("trigger") == "提前退出"]
    assert len(new_items) == 1

    risks = [r for r in RiskEntryService().query_by_contract("附件补充合同")
             if r.get("_coexistence")]
    triggers = {row.get("_trigger") for row in risks}
    assert "迟延交付" in triggers and "提前退出" in triggers
    assert len(risks) == 2, f"只追加新增风险，实际{len(risks)}"
    entries, _ = scanner.list_entries()
    matched = [e for e in entries if e.get("被扫合同") == "附件补充合同"]
    assert len(matched) == 1
    assert "第8条" in matched[0]["并存风险"]


# ============================================================
# 测试 20：历史确认风险保留登记当时的证据快照
# ============================================================
def test_confirmed_risk_keeps_evidence_snapshot():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.store import store

    scanner = ClauseScannerService()
    text = (
        "第8条 提前退出\n"
        "乙方提前退出后支付违约金，具体计算方式见附件二。\n"
    )
    appendix_v1 = "附件二\n乙方提前退出后定金不予退还，违约金与定金一并适用。\n"
    scanner.scan_contract("历史证据合同", text, appendix_v1)
    risk = RiskEntryService().query_by_contract("历史证据合同")[0]
    confirmed, msg = RiskEntryService().run_action(risk["id"], "登记风险")
    assert confirmed is not None, msg
    old_snapshot = confirmed["证据原文"]
    old_version = confirmed["原文版本"]
    assert "定金" in old_snapshot and old_version

    # 附件更正后，历史记录的证据仍然指向当时的原文。
    appendix_v2 = "附件二\n乙方提前退出后定金退还，违约金按百分之十计算。\n"
    scanner.scan_contract("历史证据合同", text, appendix_v2)
    record = store.find("risk_entry", risk["id"])
    assert record["证据原文"] == old_snapshot
    assert record["原文版本"] == old_version


# ============================================================
# 测试 21：附件补交后重试原报告，并用修正确认建议号与采纳条件
# ============================================================
def test_retry_scan_keeps_report_and_first_suggestion_number():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.services.replacement import ReplacementService
    from app.store import store

    scanner = ClauseScannerService()
    text = (
        "第7条 迟延交付\n"
        "乙方迟延交付的，每逾期一日支付合同总额千分之五的违约金；已收取的定金不予退还，"
        "违约金与定金同时适用。\n"
        "第8条 提前退出\n"
        "乙方提前退出后支付违约金，具体计算方式见附件二。\n"
    )
    result = scanner.scan_contract("重试扫描合同", text)
    report = store.find("clause_scanner", result["scan_id"])
    assert report is not None

    # 同事先在风险记录列表登记第 7 条。
    risk7 = [r for r in RiskEntryService().query_by_contract("重试扫描合同")
             if r.get("_trigger") == "迟延交付"][0]
    RiskEntryService().run_action(risk7["id"], "登记风险")
    first = [r for r in store.rows("replacement") if r.get("_risk_id") == risk7["id"]][0]
    first_code = first["登记编号"]

    # 附件补交后重试原报告。
    appendix = (
        "附件二\n"
        "乙方提前退出后已收取的定金不予退还；违约金按未履行部分总额百分之二十计算，"
        "违约金与定金一并适用。\n"
    )
    retried, msg = scanner.retry_scan(report["id"], {"附件材料": appendix})
    assert retried is not None, msg
    assert retried["id"] == report["id"], "重试应沿用原报告，不能新开报告"
    reports = [e for e in store.rows("clause_scanner")
               if e.get("被扫合同") == "重试扫描合同"]
    assert len(reports) == 1, f"不能重复派发扫描报告，实际{len(reports)}"

    risk8 = [r for r in RiskEntryService().query_by_contract("重试扫描合同")
             if r.get("_trigger") == "提前退出"]
    assert len(risk8) == 1
    assert risk7["id"] in {r["id"] for r in RiskEntryService().query_by_contract("重试扫描合同")}

    # 采纳第一份建议后再采纳第二次，建议号不变、审批只派一次。
    repl7 = [r for r in store.rows("replacement") if r.get("_risk_id") == risk7["id"]]
    assert [r["登记编号"] for r in repl7] == [first_code]
    repl_svc = ReplacementService()
    ok7, _ = repl_svc.run_action(repl7[0]["id"], "采纳建议")
    assert ok7 is not None
    ok7_again, msg7 = repl_svc.run_action(repl7[0]["id"], "采纳建议")
    assert ok7_again is None and "已采纳" in msg7
    assert len([a for a in store.rows("approval")
                if a.get("_replacement_id") == repl7[0]["id"]]) == 1

    risk8_svc = RiskEntryService()
    updated8, msg8 = risk8_svc.run_action(risk8[0]["id"], "登记风险")
    assert updated8 is not None, msg8
    repl8 = [r for r in store.rows("replacement") if r.get("_risk_id") == risk8[0]["id"]]
    assert len(repl8) == 1
    assert repl8[0]["登记编号"] != first_code

    # 修正建议能返回两处证据原文，并说明两个违约情形分别何时可以采纳。
    for repl, trigger in ((repl7[0], "迟延交付"), (repl8[0], "提前退出")):
        evidence = repl["_evidence"]
        excerpts = [e["excerpt"] for e in evidence]
        assert len([x for x in excerpts if x]) >= 2
        assert trigger in repl["适用情形"]
        assert trigger in repl["可采纳条件"]
        assert repl["_relation"] == "conflict"


# ============================================================
# 测试 22：更正后的附件若撤销并用，不能产生并存风险
# ============================================================
def test_corrected_appendix_revoking_joint_use_creates_no_risk():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.store import store

    scanner = ClauseScannerService()
    text = (
        "第8条 提前退出\n"
        "乙方提前退出的，支付违约金，具体见附件二。\n"
    )
    first = scanner.scan_contract("撤销并用合同", text)
    assert first["pending"], "附件缺失时应登记待核实"

    fixed = (
        "附件二\n"
        "乙方提前退出后定金退还；违约金按百分之十计算，不再与定金并用。\n"
    )
    retried, msg = scanner.retry_scan(first["scan_id"], {"附件材料": fixed})
    assert retried is not None, msg
    assert retried["待核实事项"] == "无"
    coexisting = [r for r in RiskEntryService().query_by_contract("撤销并用合同")
                  if r.get("_coexistence")]
    assert coexisting == [], f"更正后不应产生并存风险，实际{len(coexisting)}"


# ============================================================
# 测试 23：同一合同两处违约情形分别核验、分别取证
# ============================================================
def test_two_breach_scenarios_are_judged_separately():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.store import store

    scanner = ClauseScannerService()
    text = (
        "第7条 迟延交付\n"
        "乙方迟延交付的，支付违约金；定金不予退还，违约金与定金同时适用。\n"
        "第8条 提前退出\n"
        "乙方提前退出后，已收取的定金不予退还，违约金与定金一并适用。\n"
    )
    result = scanner.scan_contract("两处违约合同", text)
    coexisting = [f for f in result["findings"] if f.get("hit_level") == "coexistence_verified"]
    assert {f["trigger"] for f in coexisting} == {"迟延交付", "提前退出"}
    assert {f["article"] for f in coexisting} == {"第7条", "第8条"}

    risks = [r for r in RiskEntryService().query_by_contract("两处违约合同")
             if r.get("_coexistence")]
    assert len(risks) == 2
    for risk in risks:
        assert risk["并存情形"]
        assert "违约金" in risk["证据原文"] or "共同适用" in risk["证据原文"]


# ============================================================
# 测试 24：关键词扫描本身不再直接产出并存风险
# ============================================================
def test_keyword_scan_never_emits_coexistence_rule():
    from app.services.rule_engine import scan_clause

    for text in (
        "违约金金额为合同总额的50%",
        "已收取的定金不予退还",
        "违约金与定金同时适用",
        "合同同时约定了违约金和定金",
    ):
        findings = scan_clause(text)
        assert all(f["rule_id"] != "R020" for f in findings), text
