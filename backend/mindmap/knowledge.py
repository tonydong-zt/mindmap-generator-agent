"""Generation-only knowledge points and their mapping to the editable tree."""

from collections import defaultdict

from .deepseek import ModelOutputError
from .schema import ExtractedPoint, GeneratedNode, Node, walk
from .store import uid


def unique(values):
    return list(dict.fromkeys(values))


def integrate(points: list[ExtractedPoint]) -> dict[str, ExtractedPoint]:
    # A heading or list entry can be expanded by a later chunk in the same document.
    groups = defaultdict(dict)
    details = defaultdict(list)
    for point in points:
        document = point.sources[0].rsplit("-", 1)[0]
        path = tuple(point.path)
        for index, title in enumerate(path):
            groups[document, path[:index], title].setdefault(("", ""), []).extend(point.sources)
        key = (document, path, point.title)
        content = (point.body, point.latex)
        groups[key].setdefault(content, []).extend(point.sources)
        details[*key, *content].append(point)
        for title in point.members:
            groups[document, (*path, point.title), title].setdefault(("", ""), []).extend(point.sources)

    result = {}
    for (document, path, title), variants in groups.items():
        implicit = variants.pop(("", ""), []) if len(variants) > 1 else []
        for (body, latex), sources in variants.items():
            items = details[document, path, title, body, latex]
            if implicit:
                items += details[document, path, title, "", ""]
            members = unique(name for item in items for name in item.members)
            links = list({(link.relation, link.target): link for item in items for link in item.links}.values())
            result[f"p{len(result) + 1}"] = ExtractedPoint(
                title=title, path=list(path), body=body, latex=latex,
                sources=unique(sources + implicit)[:16], members=members[:36], links=links[:12],
            )
    return result


def payload(points: dict[str, ExtractedPoint], ids=None) -> list[dict]:
    selected = points if ids is None else ids
    results = []
    for key in selected:
        point = points[key]
        data = {"id": key, **point.model_dump(exclude_defaults=True)}
        if point.links:
            document = point.sources[0].rsplit("-", 1)[0]
            for link in data["links"]:
                matches = [target for target in selected if points[target].title == link["target"]
                           and points[target].sources[0].rsplit("-", 1)[0] == document]
                if len(matches) == 1:
                    link["target_id"] = matches[0]
        results.append(data)
    return results


def materialize(model: GeneratedNode, points: dict[str, ExtractedPoint], mapping: dict[str, list[str]],
                existing: Node | None = None) -> Node:
    ids = unique(model.point_ids)
    if not set(ids) <= points.keys():
        raise ModelOutputError("模型返回了未知或超出分支范围的知识点 ID",
                               feedback="Use only point IDs from the supplied points for this branch.")
    sources = unique(source for key in ids for source in points[key].sources)
    if len(sources) > 24:
        raise ModelOutputError("单个节点的来源超过上限", feedback="Use fewer supporting points per node.")
    node_id = existing.id if existing else uid()[:16]
    mapping[node_id] = ids
    previous = {child.title: child for child in existing.children} if existing else {}
    children = [materialize(child, points, mapping, previous.pop(child.title, None)) for child in model.children]
    return Node(id=node_id, title=model.title, body=model.body, latex=model.latex, sources=sources, children=children)


def coverage(root: Node, points: dict[str, ExtractedPoint], mapping: dict[str, list[str]]) -> list[dict]:
    positions = defaultdict(list)
    for node, _ in walk(root):
        for key in mapping[node.id]:
            positions[key].append(node.id)
    findings = []
    for key, point in points.items():
        if not positions[key]:
            findings.append({"point_id": key, "problem": "missing"})
        elif len(positions[key]) > 1:
            findings.append({"point_id": key, "problem": "reused", "nodes": positions[key]})
    for node, _ in walk(root):
        ids = mapping[node.id]
        if len(ids) > 1:
            findings.append({"node_id": node.id, "problem": "merged", "point_ids": ids})
        for child in node.children:
            for key in mapping[child.id]:
                point = points[key]
                if point.path and not any(points[parent].title == point.path[-1] and
                                          points[parent].path == point.path[:-1] for parent in ids):
                    findings.append({"node_id": child.id, "problem": "check_parent", "point_id": key})
    return findings
