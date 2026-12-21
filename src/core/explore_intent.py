"""Turn a research question into a reusable English search and local screening rules."""

import json
import re
import unicodedata
from datetime import date

from core import explore_ai
from utils.explore_ranks import annotate, ranks, scu_ranks

PROMPT = """将中文科研文献需求转换为英文数据库检索计划。只输出紧凑的 json 对象，不回答问题，不提供论文。
用户明确消歧时按指定语义生成短语，不能单独使用多义词。例如智能体用 AI agent、agentic、LLM agent 等，不单用 agent。示例论文可作为一路检索式，勿将其特有方法或名称设为所有论文必须满足的条件。
字段示例（仅演示格式，勿照搬）：
{"queries":["metal organic framework carbon capture","MOF CO2 adsorption"],
"concepts":[{"label":"金属有机框架","terms":["metal organic framework","MOF","MOFs"]},
{"label":"二氧化碳","terms":["carbon dioxide","CO2"]}],"exclude":[],
"year_from":0,"year_to":0,"type":"","cas":[],"jcr":[],"scu":[],"top":false,"limit":0,"note":""}
queries 给出 2 到 3 种简短互补的英文检索式，仅英文专业术语、缩写和化学式，不用布尔语法、年份、期刊等级。
concepts 只放用户明确要求同时具备的核心概念（1-5组），组间 AND，组内 OR。每组用中文 label，terms 给出英文全称、常用缩写、同义词、不同写法（最多8个）；可选偏好勿设为必须。exclude 仅放明确排除的英文术语，最多12个。
只对明确指定的条件取值。年份按给出的当前日期算，近三年含当年。type 限 article/review/空。不要综述时用 article 并将 review 放入 exclude。
cas 为中科院分区数字数组，jcr 为 Q1-Q4 数组，scu 为川大 A,A-,B,C,D,E 数组，以上或更好要展开所有符合的等级，top 为中科院 TOP 布尔值。limit 仅在指定篇数时填写 1-200。
未要求的条件使用示例中的空值。无法用以上条件验证的要求写在中文 note 提醒人工核对。"""


def plan(config, query):
    text = explore_ai._complete(
        config,
        PROMPT,
        {"request": query, "today": date.today().isoformat()},
        limit=8192,
        search_plan=True,
    )
    try:
        raw = json.loads(text)

        def terms(values, n):
            if not isinstance(values, list) or len(values) > n:
                raise ValueError
            for s in values:
                if (
                    not isinstance(s, str)
                    or not re.search("[a-zA-Z]", s)
                    or len(s) > 180
                    or re.search(r"[\u3400-\u9fff\n\r]|://", s)
                ):
                    raise ValueError
            return list(dict.fromkeys(s.strip() for s in values))

        q = terms(raw["queries"], 3)
        groups = raw["concepts"]
        if not q or not isinstance(groups, list) or not 1 <= len(groups) <= 5:
            raise ValueError
        result = dict(
            queries=q,
            concepts=[],
            exclude=terms(raw.get("exclude", []), 12),
            model=explore_ai.model_name(config),
            note=str(raw.get("note") or "")[:300],
        )
        for group in groups:
            words = terms(group["terms"], 8)
            label = group["label"]
            if not words or not isinstance(label, str) or not label.strip():
                raise ValueError
            result["concepts"].append(dict(label=label[:50], terms=words))
        for k, allowed in (
            ("cas", [1, 2, 3, 4]),
            ("jcr", ["Q1", "Q2", "Q3", "Q4"]),
            ("scu", ["A", "A-", "B", "C", "D", "E"]),
        ):
            values = raw.get(k) or []
            if not isinstance(values, list) or any(
                str(v) not in map(str, allowed) for v in values
            ):
                raise ValueError
            result[k] = [str(v) for v in values]
        result["type"] = raw.get("type") or ""
        result["top"] = raw.get("top", False)
        if (
            result["type"] not in ("", "review", "article")
            or type(result["top"]) is not bool
        ):
            raise ValueError
        for k in ("year_from", "year_to", "limit"):
            v = int(raw.get(k) or 0)
            if v and not (1 <= v <= 200 if k == "limit" else 1000 <= v <= 2100):
                raise ValueError
            result[k] = v
        return result
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise ValueError(
            "模型返回的英文检索计划格式无效，请重试或检查模型设置。"
        ) from None


def prepare(params, rule):
    for k in ("year_from", "year_to", "type", "limit"):
        if rule[k] and (not params[k] or k == "limit" and params[k] == 50):
            params[k] = rule[k]
        rule[k] = params[k]
    if params["year_to"] and params["year_from"] > params["year_to"]:
        raise ValueError("起始年份晚于截止年份，请调整条件。")
    params.update(
        mode="keyword",
        keywords=rule["queries"][0],
        extra_queries=rule["queries"][1:],
        limit=200,
    )


def norm(text):
    return re.sub(
        r"[\W_]+", " ", unicodedata.normalize("NFKC", text or "").casefold()
    ).strip()


def match(text, term):
    word = norm(term)
    return bool(
        word
        and re.search(
            r"\b"
            + re.escape(word)
            + (r"s?" if len(word) > 2 and word[-1].isalpha() else "")
            + r"\b",
            text,
        )
    )


def screen(result, rule, path):
    index, scu = ranks(path), scu_ranks(path)
    warnings = result.setdefault("warnings", [])
    if rule["note"]:
        warnings.append(rule["note"])
    if (
        rule["scu"]
        and not scu
        or (rule["cas"] or rule["jcr"] or rule["top"])
        and not index
    ):
        raise ValueError("所需期刊分级目录未加载，请检查本地缓存。")
    kept = []
    incomplete = 0
    for p in result["papers"]:
        journal = {"journal": p.get("journal")}
        annotate(journal, index, {}, scu)
        if (
            any(
                rule[k] and str(journal.get(field)) not in rule[k]
                for k, field in (
                    ("cas", "cas_zone"),
                    ("jcr", "jcr"),
                    ("scu", "scu_grade"),
                )
            )
            or rule["top"]
            and not journal.get("cas_top")
        ):
            continue
        title, abstract = norm(p["title"]), norm(p.get("abstract"))
        if any(match(title, t) or match(abstract, t) for t in rule["exclude"]):
            continue
        hits = []
        for group in rule["concepts"]:
            found = next(
                (
                    f"{group['label']}（{where} · {t}）"
                    for where, text in (("标题", title), ("摘要", abstract))
                    for t in group["terms"]
                    if match(text, t)
                ),
                None,
            )
            if found:
                hits.append(found)
        if len(hits) == len(rule["concepts"]):
            p["reason"] = "、".join(hits)
            kept.append(p)
        elif not abstract:
            incomplete += 1
    if incomplete:
        warnings.append(
            f"{incomplete} 篇候选缺少摘要且标题未命中全部概念，未纳入结果。"
        )
    result.update(papers=kept[: rule["limit"]], intent=rule, matched=len(kept))
