import re
from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel
from sqlalchemy import select

from . import documents, knowledge, prompts
from .config import Settings
from .deepseek import DeepSeek, ModelError, ModelOutputError
from .documents import Fragment
from .schema import (
    DETAIL_LIMITS, CheckIssue, ExtractedPoint, Extraction, GeneratedTree, MapContent, ModelNode, ModelTree, Node,
    Preferences, Repairs, Review, TreeSizeError, validate_tree, walk,
)
from .store import Document, MindMap, Revision, Source, Store, uid

MAX_OUTPUT_RECOVERIES = 3
OUTPUT_TOKENS = {"extract": 4800, "review": 5000, "repair": 12_000, "edit": 12_000}
BUILD_TOKENS = {"concise": 8000, "standard": 14_000, "detailed": 24_000}


class CorrectionFailed(ModelOutputError):
    pass


class State(TypedDict, total=False):
    job_id: str
    focus: str
    topics: list[tuple[str, str, str]]
    options: Preferences
    groups: list[tuple[str, list[Fragment]]]
    warnings: list[str]
    work: list[tuple[str, str, list[Fragment], Fragment | None, list[str]]]
    points: list[ExtractedPoint]
    root: Node
    mapping: dict[str, list[str]]
    indexed: dict[str, ExtractedPoint]
    issues: list[CheckIssue]
    rounds: int
    recoveries: int
    draft_only: bool
    repair_stopped: bool
    map_id: str


def comparable(value: str) -> str:
    return re.sub(r"[^\w]", "", value.casefold())


def convert(model: ModelNode, existing: Node | None = None) -> Node:
    previous = {comparable(child.title): child for child in existing.children} if existing else {}
    children = [convert(child, previous.pop(comparable(child.title), None)) for child in model.children]
    return Node(id=existing.id if existing else uid()[:16], kind=model.kind, title=model.title, body=model.body,
                latex=model.latex, sources=list(dict.fromkeys(model.sources)), children=children)


def replace(root: Node, patches: dict[str, Node | None]) -> Node | None:
    if root.id in patches:
        return patches[root.id]
    next_children = [updated for child in root.children if (updated := replace(child, patches)) is not None]
    return root.model_copy(update={"children": next_children})


def references(root: Node) -> set[str]:
    return {source for node, _ in walk(root) for source in node.sources}


def all_sources(state: State) -> dict[str, Fragment]:
    return {item.id: item for _, items in state["groups"] for item in items}


def draft_from_points(state: State) -> tuple[Node, int]:
    """Build a bounded tree from validated extraction results without another model call."""
    points = state["points"]
    options = state["options"]
    depth, limit = DETAIL_LIMITS[options.detail]
    english = options.language == "en"
    title = "、".join(name.rsplit(".", 1)[0] for name, _ in state["groups"])[:120]
    root = Node(id=uid()[:16], kind="group", title=title or ("Course notes" if english else "课件笔记"))
    if any(getattr(point, "path", []) for point in points):
        return knowledge.draft(root, points, depth, limit)
    remaining = limit - 1
    included = 0
    while included < len(points) and remaining:
        parent = root
        if min(len(points), limit - 1) > 36:
            if remaining < 2:
                break
            label = "Section" if english else "分组"
            parent = Node(id=uid()[:16], kind="group", title=f"{label} {len(root.children) + 1}")
            root.children.append(parent)
            remaining -= 1
        batch = points[included:included + min(remaining, 36)]
        parent.children.extend(Node(id=uid()[:16], title=point.title, body=point.body,
                                    latex=point.latex, sources=point.sources) for point in batch)
        included += len(batch)
        remaining -= len(batch)
    return root, included


def node_payload(node: Node) -> dict:
    return node.model_dump(exclude_defaults=True)


def mapped_payload(node: Node, mapping: dict[str, list[str]]) -> dict:
    data = node.model_dump(exclude_defaults=True, exclude={"children"})
    if mapping[node.id]:
        data["point_ids"] = mapping[node.id]
    if node.children:
        data["children"] = [mapped_payload(child, mapping) for child in node.children]
    return data


def check_sources(ids: set[str], allowed) -> None:
    if not ids <= set(allowed):
        raise ModelOutputError("模型返回了课件中不存在的引用", feedback="Use only IDs from the supplied evidence.")


def evidence_for(sources: dict[str, Fragment], requested: set[str], limit: int = 42_000) -> list[dict]:
    result = []
    remaining = limit
    for source_id, item in sources.items():
        if source_id not in requested:
            continue
        text = item.text[:max(100, min(900, limit // max(1, len(requested))))]
        remaining -= len(text) + 70
        if remaining < 0:
            break
        result.append({"id": item.id, "location": item.locator, "text": text})
    return result


class Agent:
    def __init__(self, store: Store, config: Settings, model: DeepSeek):
        self.store = store
        self.config = config
        self.model = model

    def compile(self, progress: Callable[..., None]):
        def ask[T: BaseModel, R](state: State, stage: str, prompt: str, data: dict, contract: type[T],
                                max_tokens: int, accept: Callable[[T], R], recoveries: int,
                                *, step: int = 0, steps: int = 0) -> tuple[R, int]:
            try:
                result = self.model.request(state["job_id"], stage, prompt, data, contract, max_tokens)
                return accept(result), recoveries
            except (ModelOutputError, TreeSizeError) as error:
                if recoveries >= MAX_OUTPUT_RECOVERIES:
                    raise
                progress(f"retry_{stage}", step=step, steps=steps)
                feedback = error.feedback if isinstance(error, ModelOutputError) else str(error)
                if isinstance(error, ModelOutputError) and error.truncated:
                    max_tokens = max_tokens * 3 // 2
                try:
                    result = self.model.request(state["job_id"], stage, prompt + prompts.RECOVERY,
                                                {**data, "server_feedback": feedback}, contract, max_tokens)
                    return accept(result), recoveries + 1
                except (ModelOutputError, TreeSizeError) as retry_error:
                    raise CorrectionFailed(str(retry_error)) from retry_error

        def parse(state: State):
            progress("parse")
            groups = []
            warnings = []
            for document_id, name, kind in state["topics"]:
                path = self.store.uploads / f"{document_id}.{kind}"
                items, notices = documents.parse(path, kind, document_id, self.config)
                with self.store.session.begin() as session:
                    record = session.get(Document, document_id)
                    record.warnings = notices
                    session.add_all(Source(id=item.id, document_id=document_id, locator=item.locator,
                                           page=item.page, text=item.text, ocr=item.ocr) for item in items)
                groups.append((name, items))
                warnings.extend(f"{name}：{notice}" for notice in notices)
            return {"groups": groups, "warnings": warnings, "recoveries": 0}

        def plan(state: State):
            progress("plan")
            work = []
            for filename, fragments in state["groups"]:
                previous = None
                outline = documents.outline(fragments)
                for group in documents.chunks(fragments):
                    locations = list(dict.fromkeys(item.locator for item in group))
                    work.append((filename, " → ".join(locations[:8]), group, previous, outline))
                    previous = group[-1]
            return {"work": work}

        def extract(state: State):
            points: list[ExtractedPoint] = []
            recoveries = state["recoveries"]
            omitted: list[str] = []
            for index, (filename, scope, batch, previous, outline) in enumerate(state["work"], 1):
                progress("extract", step=index, steps=len(state["work"]))
                config = state["options"]
                current = {item.id for item in batch}
                allowed = current.copy()
                context = None
                if previous:
                    context = {**previous.evidence(), "text": previous.text[-300:]}
                    allowed.add(previous.id)

                def accept(output: Extraction) -> list[ExtractedPoint]:
                    check_sources({source for point in output.points for source in point.sources}, allowed)
                    if any(not current.intersection(point.sources) for point in output.points):
                        raise ModelOutputError("知识点仅引用了上一分块", feedback="Cite at least one current evidence ID per point.")
                    return output.points

                try:
                    batch_points, recoveries = ask(
                        state, "extract", prompts.EXTRACT,
                        {"language": config.language, "detail": config.detail, "file": filename,
                         "section": scope, "focus": state.get("focus", ""),
                         "outline": outline, "context": context, "evidence": [item.evidence() for item in batch]},
                        Extraction, OUTPUT_TOKENS["extract"], accept, recoveries,
                        step=index, steps=len(state["work"]),
                    )
                except ModelOutputError as error:
                    recoveries += int(isinstance(error, CorrectionFailed))
                    omitted.append(f"{filename} 第 {index}/{len(state['work'])} 个分块（{scope}）：{error}")
                    continue
                if not batch_points:
                    omitted.append(f"{filename} 第 {index}/{len(state['work'])} 个分块（{scope}）未提取到知识点")
                points.extend(batch_points)
            if not points:
                if omitted:
                    raise ModelError(f"未得到可用于建图的知识点。{omitted[0]}")
                raise ModelError("课件没有提取到可用于建图的知识点")
            warnings = state["warnings"] + [f"提取未完成，以下分块未纳入导图：{item}" for item in omitted]
            return {"points": points, "recoveries": recoveries, "warnings": warnings}

        def integrate(state: State):
            progress("integrate")
            indexed = knowledge.integrate(state["points"])
            return {"indexed": indexed, "points": list(indexed.values())}

        def build(state: State):
            progress("build")
            config = state["options"]
            depth, count = DETAIL_LIMITS[config.detail]
            allowed = set(all_sources(state))

            mapping = {}

            def accept(result: GeneratedTree) -> Node:
                mapping.clear()
                indexed = state["indexed"]
                if any(key not in indexed for node, _ in walk(result.root) for key in node.point_ids):
                    raise ModelOutputError("模型返回了未知知识点 ID", feedback="Use only supplied point IDs.")
                plan = knowledge.compact(result.root, indexed, depth)
                root = knowledge.materialize(plan, indexed, mapping, hydrate=True)
                check_sources(references(root), allowed)
                validate_tree(root, allowed, config.detail)
                return root

            try:
                root, recoveries = ask(
                    state, "build", prompts.BUILD,
                    {"language": config.language, "detail": config.detail, "max_depth": depth,
                     "max_nodes": count, "files": [name for name, _ in state["groups"]], "focus": state.get("focus", ""),
                     "outline": [title for group in state["groups"] for title in documents.outline(group[1])],
                     "points": knowledge.plan_points(state["indexed"])},
                    GeneratedTree, BUILD_TOKENS[config.detail], accept, state["recoveries"],
                )
            except (ModelError, TreeSizeError) as error:
                root, included = draft_from_points(state)
                total = len(state["points"])
                warning = (f"建树未完成，已保存可编辑草稿（{included}/{total} 个知识点），"
                           f"请核对层级和内容。原因：{error}")
                if included < total:
                    warning += " 其余知识点受当前节点上限限制，未纳入草稿。"
                return {"root": root, "draft_only": True, "warnings": [*state["warnings"], warning]}
            return {"root": root, "mapping": mapping, "recoveries": recoveries}

        def review(state: State):
            progress("review")
            sources = all_sources(state)
            root = state["root"]
            used = references(root)
            omitted = list(dict.fromkeys(source for point in state["points"] for source in point.sources
                                         if source not in used))
            requested = used | set(omitted[:80])
            evidence = evidence_for(sources, requested)
            supplied = {item["id"] for item in evidence}
            truncated = [item["id"] for item in evidence if len(item["text"]) < len(sources[item["id"]].text)]
            groups = knowledge.classifications(root, state["indexed"], state["mapping"])
            findings = knowledge.coverage(root, state["indexed"], state["mapping"], groups)
            missing = [item["point_id"] for item in findings if item["problem"] == "missing"]
            draft = mapped_payload(root, state["mapping"])
            node_ids = {node.id for node, _ in walk(root)}

            def accept(result: Review) -> list[CheckIssue]:
                check_sources({source for issue in result.issues for source in issue.sources}, supplied)
                if any(not set(issue.point_ids) <= state["indexed"].keys() for issue in result.issues):
                    raise ModelOutputError("质量检查返回了未知知识点", feedback="Use only supplied point IDs.")
                if any(issue.node_id not in node_ids for issue in result.issues):
                    raise ModelOutputError("质量检查返回了不存在的节点",
                                           feedback="Use only node IDs found in the supplied draft.")
                return result.issues

            try:
                issues, recoveries = ask(
                    state, "review", prompts.REVIEW,
                    {"language": state["options"].language, "detail": state["options"].detail,
                     "draft": draft, "evidence": evidence, "coverage": findings,
                     "covered_classifications": groups,
                     "points": knowledge.payload(state["indexed"]),
                     "unavailable_sources": sorted((used | set(omitted)) - supplied),
                     "truncated_sources": truncated},
                    Review, OUTPUT_TOKENS["review"], accept, state["recoveries"],
                )
            except ModelError as error:
                return {"repair_stopped": True,
                        "warnings": [*state["warnings"], f"质量检查未完成，已保存可编辑草稿：{error}"]}
            reported = {key for issue in issues for key in issue.point_ids}
            unreported = [key for key in missing if key not in reported]
            if len(state["indexed"]) > DETAIL_LIMITS[state["options"].detail][1]:
                unreported = []
            if unreported:
                titles = "、".join(state["indexed"][key].title for key in unreported[:5])
                issues.append(CheckIssue(node_id=root.id, kind="missing", point_ids=unreported[:160],
                                         message=f"未映射的知识点（{len(unreported)} 个）：{titles}"[:240]))
            if used - supplied or truncated:
                issues.append(CheckIssue(node_id=root.id, kind="insufficient_evidence",
                                         message=f"复核未收到 {len(used - supplied)} 条引用，另有 {len(truncated)} 条仅提供摘录。"))
            return {"issues": issues, "recoveries": recoveries}

        def repair(state: State):
            progress("repair", step=state["rounds"] + 1, steps=2)
            sources = all_sources(state)
            root = state["root"]
            actionable = [issue for issue in state["issues"] if issue.kind != "insufficient_evidence"]
            targets = {issue.node_id for issue in actionable}
            mapping = state["mapping"].copy()
            indexed = state["indexed"]
            groups = knowledge.classifications(root, indexed, mapping)
            total = sum(1 for _ in walk(root))
            depth, count = DETAIL_LIMITS[state["options"].detail]
            branches = []
            contexts = {}
            covered: set[str] = set()
            for node, level in walk(root):
                if node.id not in targets or node.id in covered or len(branches) >= 12:
                    continue
                descendants = {child.id for child, _ in walk(node)}
                covered |= descendants
                issues = [issue for issue in actionable if issue.node_id in descendants]
                ids = [key for child, _ in walk(node) for key in mapping[child.id] + groups.get(child.id, [])]
                ids.extend(key for issue in issues for key in issue.point_ids)
                ids = list(dict.fromkeys(ids))
                wanted = references(node) | {source for issue in issues for source in issue.sources}
                wanted.update(source for key in ids for source in indexed[key].sources)
                evidence = evidence_for(sources, wanted)
                number = len(branches) + 1
                supplied = {item["id"] for item in evidence}
                contexts[number] = (node, {key: indexed[key] for key in ids}, supplied)
                branch_titles = {child.id: child.title for child, _ in walk(node)}
                problems = [{**issue.model_dump(exclude={"node_id"}), "topic": branch_titles[issue.node_id]}
                            for issue in issues]
                tree = mapped_payload(node, mapping)
                branches.append({"number": number, "tree": tree, "issues": problems,
                                 "points": knowledge.payload(indexed, ids),
                                 "max_depth": depth - level + 1, "max_nodes": count - total + len(descendants),
                                 "is_root": node.id == root.id, "evidence": evidence})

            def accept(result: Repairs) -> Node:
                mapping.update(state["mapping"])
                patches: dict[str, Node | None] = {}
                for patch in result.patches:
                    if patch.branch not in contexts:
                        raise ModelOutputError("局部修正返回了超出范围的分支",
                                               feedback="Use only branch numbers listed in the request.")
                    existing, branch_points, allowed = contexts[patch.branch]
                    if existing.id in patches:
                        raise ModelOutputError("局部修正重复修改同一分支",
                                               feedback="Return at most one patch per branch number.")
                    if patch.replacement is None:
                        if existing.id == root.id:
                            raise ModelOutputError("局部修正不能移除中心主题",
                                                   feedback="The root branch requires a non-null replacement.")
                        patches[existing.id] = None
                    else:
                        updated = knowledge.materialize(patch.replacement, branch_points, mapping, existing,
                                                        is_root=existing.id == root.id)
                        check_sources(references(updated), allowed)
                        patches[existing.id] = updated
                updated_root = replace(root, patches)
                assert updated_root is not None
                validate_tree(updated_root, set(sources), state["options"].detail)
                previous = {key for node, _ in walk(root) for key in state["mapping"][node.id]}
                current = {key for node, _ in walk(updated_root) for key in mapping[node.id]}
                current.update(key for ids in knowledge.classifications(updated_root, indexed, mapping).values()
                               for key in ids)
                removable = {key for issue in actionable if issue.kind == "unsupported"
                             for key in issue.point_ids}
                if previous - current - removable:
                    raise ModelOutputError("修正遗漏已有知识点", feedback="Preserve all unaffected point IDs.")
                if len(root.children) > 1 and len(updated_root.children) < 2:
                    raise ModelOutputError("修正丢失主要章节", feedback="Keep the main branches of the full tree.")
                return updated_root

            try:
                updated_root, recoveries = ask(
                    state, "repair", prompts.REPAIR,
                    {"language": state["options"].language, "branches": branches,
                     "max_depth": depth, "max_nodes": count},
                    Repairs, OUTPUT_TOKENS["repair"], accept, state["recoveries"],
                    step=state["rounds"] + 1, steps=2,
                )
            except (ModelError, TreeSizeError) as error:
                return {"repair_stopped": True,
                        "warnings": [*state["warnings"], f"局部修正未完成，已保存可编辑草稿：{error}"]}
            mapping = {node.id: mapping[node.id] for node, _ in walk(updated_root)}
            return {"root": updated_root, "mapping": mapping, "rounds": state["rounds"] + 1,
                    "issues": [], "recoveries": recoveries}

        def save(state: State):
            progress("save")
            root = state["root"]
            validate_tree(root, set(all_sources(state)), state["options"].detail)
            warnings = state["warnings"] + [item.message for item in state["issues"]]
            contents = MapContent(root=root).model_dump()
            with self.store.session.begin() as session:
                record = MindMap(job_id=state["job_id"], title=root.title, content=contents,
                                 preferences=state["options"].model_dump(), warnings=warnings,
                                 document_ids=[doc_id for doc_id, _, _ in state["topics"]])
                session.add(record)
                session.flush()
                session.add(Revision(map_id=record.id, revision=1, content=contents, kind="generated"))
            return {"map_id": record.id}

        graph = StateGraph(State)
        for name, node in [("parse", parse), ("plan", plan), ("extract", extract), ("integrate", integrate),
                           ("build", build), ("review", review), ("repair", repair), ("save", save)]:
            graph.add_node(name, node)
        steps = [START, "parse", "plan", "extract", "integrate", "build"]
        for current, following in zip(steps, steps[1:]):
            graph.add_edge(current, following)
        graph.add_conditional_edges("build", lambda state: "save" if state.get("draft_only") else "review",
                                    {"save": "save", "review": "review"})
        graph.add_conditional_edges("review", lambda state: "repair" if (
            any(issue.kind != "insufficient_evidence" for issue in state["issues"])
            and state["rounds"] < 2 and not state.get("repair_stopped")
        ) else "save",
                                    {"repair": "repair", "save": "save"})
        graph.add_conditional_edges("repair", lambda state: "save" if state.get("repair_stopped") else "review",
                                    {"save": "save", "review": "review"})
        graph.add_edge("save", END)
        return graph.compile()

    def edit(self, record: MindMap, selected: Node, instruction: str, root: Node) -> Node:
        with self.store.session() as session:
            rows = session.execute(
                select(Source, Document.name).join(Document).where(Source.document_id.in_(record.document_ids))
            ).all()
        source_map = {row.id: Fragment(row.id, f"{title} · {row.locator}", row.page, row.text, row.ocr)
                      for row, title in rows}
        requirements = {term.casefold() for term in re.findall(r"[a-zA-Z0-9]{3,}|[\u3400-\u9fff]", instruction)}
        ranked = sorted(source_map.values(), key=lambda item: sum(term in item.text.casefold() for term in requirements),
                        reverse=True)
        wanted = references(selected) | {item.id for item in ranked[:8]}
        evidence = evidence_for(source_map, wanted)
        reviewed = self.model.request(
            record.job_id, "edit", prompts.EDIT,
            {"language": record.preferences["language"], "instruction": instruction,
             "branch": node_payload(selected), "evidence": evidence},
            ModelTree, OUTPUT_TOKENS["edit"],
        )
        proposed = convert(reviewed.root, selected)
        check_sources(references(proposed), (item["id"] for item in evidence))
        updated = replace(root, {selected.id: proposed})
        assert updated is not None
        validate_tree(updated, set(source_map))
        return proposed

