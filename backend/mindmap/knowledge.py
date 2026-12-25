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
    member_lists = []
    for point in points:
        document = point.sources[0].rsplit("-", 1)[0]
        path = tuple(point.path)
        for index, title in enumerate(path):
            groups[document, path[:index], title].setdefault(("", ""), []).extend(point.sources)
        key = (document, path, point.title)
        content = (point.body, point.latex)
        groups[key].setdefault(content, []).extend(point.sources)
        details[*key, *content].append(point)
        if point.members:
            member_lists.append((document, (*path, point.title), point))

    # A list may name a topic already explained under a more specific heading.
    # Reuse a unique match within the document, retaining ambiguous paths separately.
    names = defaultdict(list)
    for key in groups:
        names[key[0], key[2]].append(key)
    for document, path, point in member_lists:
        for title in point.members:
            key = (document, path, title)
            matches = names[document, title]
            if key not in groups and len(matches) == 1:
                key = matches[0]
            groups[key].setdefault(("", ""), []).extend(point.sources)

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


def is_heading(point: ExtractedPoint) -> bool:
    return not (point.body or point.latex or point.links)


def materialize(model: GeneratedNode, points: dict[str, ExtractedPoint], mapping: dict[str, list[str]],
                existing: Node | None = None, *, is_root: bool = True) -> Node:
    if model.kind == "group" and len(model.children) < (1 if is_root else 2):
        raise ModelOutputError("结构节点缺少子节点", feedback="Use at least two children per group, except the root.")
    if model.kind == "group" and any(child.title == model.title for child in model.children):
        raise ModelOutputError("结构节点重复了子节点标题", feedback="Do not repeat a group title as its own child.")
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
    children = [materialize(child, points, mapping, previous.pop(child.title, None), is_root=False)
                for child in model.children]
    if len(ids) == 1 and len(children) >= 2 and not model.latex:
        point = points[ids[0]]
        if (is_heading(point) and point.title == model.title and point.members
                and set(point.members) == {child.title for child in children}
                and all(child.kind == "group" or any(points[key].title == child.title
                        for key in mapping[child.id]) for child in children)):
            mapping[node_id] = []
            return Node(id=node_id, kind="group", title=model.title, children=children)
    return Node(id=node_id, kind=model.kind, title=model.title, body=model.body, latex=model.latex,
                sources=sources, children=children)


def classifications(root: Node, points: dict[str, ExtractedPoint], mapping: dict[str, list[str]]) -> dict[str, list[str]]:
    """A heading covers a classification only when its descendants support the same source path."""
    headings = defaultdict(list)
    for key, point in points.items():
        if is_heading(point):
            headings[point.title].append(key)
    result = {}
    for node, _ in walk(root):
        if node.kind != "group":
            continue
        descendants = [points[key] for child, _ in walk(node) for key in mapping[child.id]]
        covered = []
        for key in headings[node.title]:
            point = points[key]
            path = [*point.path, point.title]
            document = point.sources[0].rsplit("-", 1)[0]
            members = {child.title if child.path == path else child.path[len(path)]
                       for child in descendants if child.path[:len(path)] == path
                       and child.sources[0].rsplit("-", 1)[0] == document}
            if point.members:
                members.update(child.title for child in descendants if set(child.sources) & set(point.sources))
            if members and set(point.members) <= members:
                covered.append(key)
        result[node.id] = covered
    return result


def coverage(root: Node, points: dict[str, ExtractedPoint], mapping: dict[str, list[str]],
             groups: dict[str, list[str]] | None = None) -> list[dict]:
    if groups is None:
        groups = classifications(root, points, mapping)
    positions = defaultdict(list)
    for node, _ in walk(root):
        for key in mapping[node.id] + groups.get(node.id, []):
            positions[key].append(node.id)
    findings = []
    for key, point in points.items():
        if not positions[key]:
            findings.append({"point_id": key, "problem": "missing"})
        elif len(positions[key]) > 1:
            findings.append({"point_id": key, "problem": "reused", "nodes": positions[key]})
    for node, _ in walk(root):
        ids = mapping[node.id]
        parents = ids + groups.get(node.id, [])
        if len(ids) > 1:
            findings.append({"node_id": node.id, "problem": "merged", "point_ids": ids})
        for child in node.children:
            for key in mapping[child.id] + groups.get(child.id, []):
                point = points[key]
                if point.path and not any(points[parent].title == point.path[-1] and
                                          points[parent].path == point.path[:-1] for parent in parents):
                    findings.append({"node_id": child.id, "problem": "check_parent", "point_id": key})
    return findings
