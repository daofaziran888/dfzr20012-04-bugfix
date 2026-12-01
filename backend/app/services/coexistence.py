"""违约金与定金并存判定：按违约情形核对两项救济的适用范围与触发条件。

判定不以单个关键词作为并存证据。只有同时满足以下条件才形成并存风险：

1. 同一合同条文（或该条文明确引用、且已提交的附件）中，违约金与定金两项救济都实际出现；
2. 两项救济落在同一个违约情形（同一义务、同一触发条件）之下；
3. 原文存在允许两项救济共同成立的明确表述（同时、一并、并用、共同适用等）；
4. 原文没有明确约定择一适用（择一、选择其一、只能适用其一、不得并用等）。

附件尚未提交时，只能登记为「待附件核实」，不能作为风险派发。附件补齐后再次扫描，
会按同一违约情形重新核验，只有新证实且此前不存在的风险才会追加。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

ARTICLE_HEADING = re.compile(r"第\s*([0-9一二三四五六七八九十百零〇两]+)\s*条")
APPENDIX_REF = re.compile(r"(?:见|参见|详见|依据|根据|按照|依照)?\s*(?:《)?附件\s*([一二三四五六七八九十0-9]+)")
APPENDIX_HEADING = re.compile(
    r"(?:(?<=\n)|(?<=\A))\s*(?:《)?附件\s*([一二三四五六七八九十0-9]+)(?:》)?\s*(?:[：:]\s*|\n|$)"
)
# 条款中引用其它条文的位置，不应被当成分条标题。
REFERENCE_CUES = ("见", "参见", "详见", "根据", "依据", "按照", "依照", "参照", "前述", "上述", "本")

# 违约情形（义务 + 触发条件）词表。顺序影响同一句出现多个触发词时的归类。
TRIGGER_DEFS: list[tuple[str, re.Pattern[str]]] = [
    ("迟延交付", re.compile(r"迟延交付|逾期交付|延期交付|逾期交货|迟延交货|逾期到货|延期交货")),
    ("提前退出", re.compile(r"提前退出|提前终止|提前解除|提前退场|提前解约|提前离场")),
    ("逾期付款", re.compile(r"逾期付款|迟延付款|延期付款|逾期支付|迟延支付|延期支付")),
    ("质量不合格", re.compile(r"质量不合格|质量瑕疵|质量不符合|质量违约|验收不合格")),
    ("违反保密义务", re.compile(r"违反保密|泄露保密|泄密")),
    ("违反竞业限制", re.compile(r"违反竞业")),
]
# 兜底只匹配真正的违约行为表述，避免把「违约金」本身当成触发条件。
GENERAL_BREACH = re.compile(r"违约行为|违约情形|发生违约|违约时|违约的|违反本合同|违反合同约定")

# 明确择一：出现任意一项即表示不允许共同成立。
CHOOSE_ONE_RE = re.compile(
    r"择一(?:适用)?|选择适用|选择其一|二者选一|任选其一|择其一|"
    r"只能(?:选择|适用|主张)(?:其)?一|仅(?:能|得|可)(?:选择|适用|主张)(?:其)?一|"
    r"不得同时(?:适用|主张)?|不得并用|不能同时(?:适用|主张)?|不可同时|不能并用|"
    r"不并用|不可兼得|不能兼得|不得兼得|只能主张其一|仅能主张其一|"
    r"不再(?:与|和|同)?[^。；;\n]{0,6}并用|不再(?:同时)?(?:适用|主张|承担)|"
    r"不予(?:同时)?(?:适用|主张|并用)|无须(?:同时)?(?:适用|主张)"
)
# 两项救济之间使用「或 / 或者」也属于择一。
CHOOSE_ONE_BETWEEN_RE = re.compile(
    r"(?:违约金|定金)[^。；;\n]{0,10}(?:或者|或)[^。；;\n]{0,10}(?:定金|违约金)"
)
# 明确允许共同成立。
JOINT_RE = re.compile(
    r"同时(?:适用|主张|承担|执行|没收|支付)|一并(?:适用|主张|承担|执行|没收|支付)|"
    r"并用|并行|共同适用|共同承担|同时存在|均(?:可|应|须|需)(?:适用|主张|承担|支付)|"
    r"两项(?:责任|救济|违约金|定金)?(?:均|都|同时)|双罚"
)
# 「且 / 并 / 以及」只连接条款，不必然表示两项救济可以共同主张；
# 并存必须有明确的共同适用表述，因此不把普通连接词当作并用证据。
# 「只 / 仅 / 单独」+ 救济，表示该项救济单独成立，另一项不再重复主张。
SOLE_RE = re.compile(r"只(?:能|可|应|得)(?:主张|适用|收取|没收)|单独(?:适用|主张)")

SENTENCE_END = re.compile(r"[。；;\n]")
FRAGMENT_END = re.compile(r"[,，。；;\n]")


def normalize(text: str) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n")


def sentences(text: str) -> list[tuple[int, int, str]]:
    """按句号/分号/换行切句，保留原文位置，供证据摘录取原句。"""
    result: list[tuple[int, int, str]] = []
    start = 0
    for match in SENTENCE_END.finditer(text):
        end = match.end()
        chunk = text[start:end].strip()
        if chunk:
            result.append((start, end, chunk))
        start = end
    tail = text[start:].strip()
    if tail:
        result.append((start, len(text), tail))
    return result


def _fragment(text: str, start: int, end: int, keyword: str) -> tuple[int, int, str]:
    """截取关键词所在的分句作为最小可复核原文。"""
    keyword_at = text.find(keyword, start, end)
    if keyword_at < 0:
        return start, end, text[start:end].strip()
    frag_start = start
    for match in FRAGMENT_END.finditer(text, start, keyword_at):
        frag_start = match.end()
    frag_end = end
    following = FRAGMENT_END.search(text, keyword_at + len(keyword), end)
    if following:
        frag_end = following.end()
    return frag_start, frag_end, text[frag_start:frag_end].strip()


def source_digest(source: str) -> str:
    """原文版本指纹：同一条文或附件不同版本可据此复核。"""
    material = re.sub(r"[ \t　]+", "", normalize(source))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def version_label(kind: str, source: str) -> str:
    return f"{kind}@{source_digest(source)}"


def _heading_is_reference(text: str, start: int) -> bool:
    prefix = text[max(0, start - 8):start].strip()
    return any(prefix.endswith(cue) for cue in REFERENCE_CUES)


def parse_contract_text(text: str) -> dict[str, Any]:
    """把合同全文解析为条文、附件和前言三部分。

    条文标题取「第X条」；条款里「见第X条」「根据第X条」这类引用不会被误当标题。
    附件标题取行首「附件X：」或「附件X」独占一行；正文中「见附件二」只是引用。
    """
    text = normalize(text)
    headings: list[tuple[int, int, str, str]] = []  # start, end, kind, label
    for match in ARTICLE_HEADING.finditer(text):
        if _heading_is_reference(text, match.start()):
            continue
        headings.append((match.start(), match.end(), "article", match.group(1)))
    for match in APPENDIX_HEADING.finditer(text):
        headings.append((match.start(), match.end(), "appendix", match.group(1)))
    headings.sort(key=lambda item: item[0])

    articles: list[dict[str, Any]] = []
    appendixes: dict[str, dict[str, Any]] = {}
    preamble_end = headings[0][0] if headings else len(text)
    preamble = text[:preamble_end].strip()

    for index, (start, end, kind, label) in enumerate(headings):
        next_start = headings[index + 1][0] if index + 1 < len(headings) else len(text)
        body = text[end:next_start].strip()
        if kind == "article":
            content = body
            # 去掉尾部的附件标题残留（正常不会出现，防御性处理）。
            refs = [ref for ref in APPENDIX_REF.findall(content)]
            articles.append({
                "title": f"第{label}条",
                "content": content,
                "appendix_ref": refs[0] if refs else None,
            })
        else:
            if body:
                appendixes[label] = {
                    "text": body,
                    "version": version_label(f"附件{label}", body),
                }
    if not articles and preamble:
        articles.append({"title": "合同正文", "content": preamble, "appendix_ref": None})
    elif preamble:
        # 前言不参与并存判定，但保留供审计。
        articles.insert(0, {"title": "合同前言", "content": preamble, "appendix_ref": None})
    return {"articles": articles, "appendixes": appendixes}


def _trigger_for(text: str) -> str | None:
    for label, pattern in TRIGGER_DEFS:
        if pattern.search(text):
            return label
    if GENERAL_BREACH.search(text):
        return "一般违约"
    return None


def _choose_one(sentence: str) -> bool:
    return bool(
        CHOOSE_ONE_RE.search(sentence)
        or CHOOSE_ONE_BETWEEN_RE.search(sentence)
        or SOLE_RE.search(sentence)
    )


def _joint(sentence: str) -> bool:
    return bool(JOINT_RE.search(sentence))


def _evidence_item(
    sentence: str,
    start: int,
    end: int,
    keyword: str,
    article: str,
    source_kind: str,
    source_ref: str,
    source_version: str,
    trigger: str,
    relief: str,
    full_text: str,
) -> dict[str, Any]:
    frag_start, frag_end, fragment = _fragment(full_text, start, end, keyword)
    return {
        "source": source_kind,
        "source_ref": source_ref,
        "source_version": source_version,
        "article": article,
        "trigger": trigger,
        "relief": relief,
        "excerpt": fragment or sentence,
        "sentence": sentence,
        "excerpt_start": start,
        "excerpt_end": end,
        "fragment_start": frag_start,
        "fragment_end": frag_end,
    }


def _scan_source(
    text: str,
    article: str,
    source_kind: str,
    source_ref: str,
    source_version: str,
) -> dict[str, dict[str, Any]]:
    """扫描一个来源（条文正文或附件）并按违约情形归类证据。"""
    groups: dict[str, dict[str, Any]] = {}
    carry: str | None = None
    for start, end, sentence in sentences(text):
        explicit = _trigger_for(sentence)
        if explicit:
            carry = explicit
        trigger = explicit or carry
        if trigger is None:
            continue
        group = groups.setdefault(trigger, {
            "trigger": trigger,
            "penalty": [], "deposit": [], "joint": [], "choose_one": [],
        })
        if _joint(sentence):
            group["joint"].append(_evidence_item(
                sentence, start, end, "违约金", article, source_kind,
                source_ref, source_version, trigger, "共同适用", text))
        if _choose_one(sentence):
            group["choose_one"].append(_evidence_item(
                sentence, start, end, "违约金", article, source_kind,
                source_ref, source_version, trigger, "择一", text))
        if "违约金" in sentence:
            group["penalty"].append(_evidence_item(
                sentence, start, end, "违约金", article, source_kind,
                source_ref, source_version, trigger, "违约金", text))
        if "定金" in sentence:
            group["deposit"].append(_evidence_item(
                sentence, start, end, "定金", article, source_kind,
                source_ref, source_version, trigger, "定金", text))
    return groups


def _merge_groups(target: dict[str, dict[str, Any]], source: dict[str, dict[str, Any]]) -> None:
    for trigger, group in source.items():
        merged = target.setdefault(trigger, {
            "trigger": trigger,
            "penalty": [], "deposit": [], "joint": [], "choose_one": [],
        })
        for key in ("penalty", "deposit", "joint", "choose_one"):
            merged[key].extend(group[key])


def _judge(group: dict[str, Any]) -> dict[str, Any]:
    penalty = group["penalty"]
    deposit = group["deposit"]
    joint = group["joint"]
    choose_one = group["choose_one"]

    if choose_one:
        reason = "原文明确约定择一适用，不能共同成立"
    elif not penalty or not deposit:
        reason = "两项救济未在同一违约情形下同时出现"
    elif not joint:
        reason = "缺少允许两项救济共同成立的原文表述"
    else:
        reason = ""

    if reason:
        return {"trigger": group["trigger"], "verified": False, "reason": reason, "evidence": []}

    # 两处原文分别取违约金与定金的原句；若两项救济落在同一句中，
    # 退回到各自包含关键词的分句，保证两处原文可分别复核。
    evidence = [penalty[0], deposit[0]]
    evidence.append({**joint[0], "relief": "共同适用"})
    return {
        "trigger": group["trigger"],
        "verified": True,
        "reason": "同一违约情形下两项救济均出现且允许共同成立",
        "evidence": evidence,
    }


def analyze_article(
    title: str,
    content: str,
    appendix_text: str | None = None,
    appendix_ref: str | None = None,
    appendix_version: str | None = None,
) -> dict[str, Any]:
    """分析一条合同条文（必要时连同其引用且已提交的附件）。"""
    content = normalize(content)
    if appendix_ref is None:
        # 条文正文写了「见附件X」即视为引用；是否提交由 appendix_text 判断。
        refs = APPENDIX_REF.findall(content)
        appendix_ref = refs[0] if refs else None
    body_version = version_label(f"{title}正文", content)
    groups = _scan_source(content, title, "clause", title, body_version)

    appendix_state = "未引用附件"
    if appendix_ref:
        appendix_body = normalize(appendix_text or "")
        if appendix_body.strip():
            appendix_state = "已提交"
            appendix_version = appendix_version or version_label(
                f"附件{appendix_ref}", appendix_body)
            _merge_groups(groups, _scan_source(
                appendix_body,
                f"{title}（附件{appendix_ref}）",
                "appendix",
                f"附件{appendix_ref}",
                appendix_version,
            ))
        else:
            appendix_state = "附件缺失"

    judgments = [_judge(group) for group in groups.values()]
    confirmed = [j for j in judgments if j["verified"]]
    rejected = [j for j in judgments if not j["verified"] and j.get("reason")]
    pending_reason = ""
    if appendix_state == "附件缺失":
        pending_reason = f"条文引用的附件{appendix_ref}尚未提交，无法核实两项救济是否共同适用"

    has_relief = "违约金" in content or "定金" in content
    responsibility_hint = re.search(
        r"违约|责任|赔偿|定金|罚则|违约金|处罚", content) is not None
    if confirmed:
        state = "已证实并存"
    elif appendix_state == "附件缺失" and (has_relief or responsibility_hint):
        # 条文把违约责任指向未提交的附件时，只能登记待核实，不能先报并存。
        state = "待附件核实"
    else:
        state = "无并存风险"

    return {
        "title": title,
        "state": state,
        "confirmed": confirmed,
        "rejected": rejected,
        "appendix_ref": appendix_ref,
        "appendix_state": appendix_state,
        "pending_reason": pending_reason,
        "source_versions": {
            "clause": body_version,
            **({"appendix": appendix_version} if appendix_version else {}),
        },
    }


def analyze_contract(
    articles: list[dict[str, Any]],
    appendixes: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """分析合同中全部条文。appendixes 的键为附件号，值为 {text, version}。"""
    appendixes = appendixes or {}
    results: list[dict[str, Any]] = []
    for article in articles:
        title = str(article.get("title", ""))
        content = normalize(article.get("content", ""))
        refs = APPENDIX_REF.findall(content)
        ref = str(article.get("appendix_ref") or (refs[0] if refs else "")) or None
        payload = appendixes.get(ref) if ref else None
        results.append(analyze_article(
            title, content,
            appendix_text=(payload or {}).get("text"),
            appendix_ref=ref,
            appendix_version=(payload or {}).get("version"),
        ))
    return {
        "articles": results,
        "confirmed": [
            {
                "title": r["title"],
                "trigger": j["trigger"],
                "evidence": j["evidence"],
                "source_versions": r["source_versions"],
            }
            for r in results for j in r["confirmed"]
        ],
        "pending": [
            {
                "title": r["title"],
                "trigger": None,
                "appendix_ref": r["appendix_ref"],
                "reason": r["pending_reason"],
                "source_versions": r["source_versions"],
            }
            for r in results if r["state"] == "待附件核实"
        ],
    }


def coexistence_findings(analysis: dict[str, Any], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """把分析结果转换成风险发现，沿用条款扫描原有字段结构。"""
    findings: list[dict[str, Any]] = []
    for item in analysis.get("confirmed", []):
        findings.append({
            "rule_id": rule["id"],
            "rule_name": rule["name"],
            "risk_level": rule["risk_level"],
            "risk_category": rule["category"],
            "matched_keywords": ["违约金", "定金"],
            "matched_patterns": [],
            "matched_excerpts": [e["excerpt"] for e in item["evidence"]][:3],
            "suggestion": rule["suggestion"],
            "resolution": rule["resolution"],
            "hit_level": "coexistence_verified",
            "trigger": item["trigger"],
            "article": item["title"],
            "evidence": item["evidence"],
            "source_versions": item["source_versions"],
        })
    return findings


def evidence_covers_both_reliefs(evidence: list[dict[str, Any]]) -> bool:
    """并存证据必须同时包含违约金与定金两项救济的原文。"""
    reliefs = {str(item.get("relief", "")) for item in evidence}
    return "违约金" in reliefs and "定金" in reliefs


def validate_snapshot(evidence: list[dict[str, Any]], trigger: str) -> str:
    """校验一份并存证据快照，返回不通过的原因；通过时返回空串。"""
    if not evidence:
        return "缺少并存风险证据"
    if not trigger:
        return "缺少违约情形"
    if not evidence_covers_both_reliefs(evidence):
        return "证据未同时覆盖违约金与定金两项救济"
    if not any(item.get("relief") == "共同适用" for item in evidence):
        return "缺少两项救济共同适用的原文"
    if len({item.get("trigger") for item in evidence}) != 1:
        return "证据来自不同违约情形，不能作为并存依据"
    if {item.get("trigger") for item in evidence} != {trigger}:
        return "证据的违约情形与登记情形不一致"
    if not all(item.get("source_version") and item.get("excerpt") for item in evidence):
        return "证据缺少原文或原文版本"
    return ""
