"""Generation-only knowledge points and their mapping to the editable tree."""

from collections import defaultdict, deque

from .deepseek import ModelOutputError
from .schema import ExtractedPoint, GeneratedNode, Node, walk
from .store import uid


def unique(values):
    return list(dict.fromkeys(values))


def title_key(title: str) -> str:
    return " ".join(title.casefold().split())


def integrate(points: list[ExtractedPoint]) -> dict[str, ExtractedPoint]:
    # A heading or list entry can be expanded by a later chunk in the same document.
    groups = defaultdict(dict)
    details = defaultdict(list)
    member_lists = []
    titles = {}
    for point in points:
        document = point.sources[0].rsplit("-", 1)[0]
        names = [titles.setdefault((document, title_key(name)), name) for name in [*point.path, point.title]]
        title = names[-1]
        path = tuple(name for name in unique(names[:-1]) if name != title)
        for index, heading in enumerate(path):
            groups[document, path[:index], heading].setdefault(("", ""), []).extend(point.sources)
        key = (document, path, title)
        content = (point.body, point.latex)
        groups[key].setdefault(content, []).extend(point.sources)
        details[*key, *content].append(point)
        if point.members:
            member_lists.append((document, (*path, title), point))

    # A list may name a topic already explained under a more specific heading.
    # Reuse a unique match within the document, retaining ambiguous paths separately.
    names = defaultdict(list)
    for key in groups:
        names[key[0], key[2]].append(key)
    for document, path, point in member_lists:
        for name in point.members:
            title = titles.setdefault((document, title_key(name)), name)
            if title in path:
                continue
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
            members = unique(titles[document, title_key(name)] for item in items for name in item.members
                             if titles[document, title_key(name)] not in (*path, title))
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


def plan_points(points: dict[str, ExtractedPoint]) -> list[dict]:
    rows = payload(points)
    for row in rows:
        row.pop("sources")
        if "body" in row:
            row["body"] = row["body"][:100]
    return rows


def draft(root: Node, points: list[ExtractedPoint], depth: int, limit: int) -> tuple[Node, int]:
    """Select across branches before spending the remaining space on deeper details."""
    parents = {}
    branches = defaultdict(list)
    merged = defaultdict(list)
    seen = {}
    levels = {root.id: 1}
    ancestors = {}
    for point in points:
        document = point.sources[0].rsplit("-", 1)[0]
        path = tuple(point.path)
        parent = parents.get((document, path), root)
        if path and parent is root:
            continue
        while levels[parent.id] >= depth:
            parent = ancestors[parent.id]
        name = title_key(point.title)
        candidates = branches[parent.id]
        key = (document, path[:1], name, point.latex)
        existing = seen.get(key)
        if existing:
            sources = unique(existing.sources + point.sources)
            body = "\n".join(unique(v for v in (existing.body, point.body) if v))
            if len(sources) > 24 or len(body) > 3000:
                continue
            existing.sources = sources
            existing.body = body
            node = existing
        else:
            node = Node(id=uid()[:16], title=point.title, body=point.body, latex=point.latex, sources=point.sources)
            candidates.append(node)
            seen[key] = node
            ancestors[node.id] = parent
            levels[node.id] = levels[parent.id] + 1
        parents[document, (*path, point.title)] = node
        merged[node.id].append(point)

    # A single heading with no explanation can be folded into its only child.
    def collapse(node):
        children = [collapse(child) for child in branches[node.id]]
        if node is not root and not node.body and not node.latex and len(children) == 1 and not any(
                point.members for point in merged[node.id]):
            child = children[0]
            sources = unique(child.sources + node.sources)
            if len(sources) <= 24:
                child.sources = sources
                merged[child.id].extend(merged[node.id])
                return child
        # Do not let a list of empty navigation labels crowd out explanations.
        if node is not root and len(children) > 1 and all(not child.body and not child.latex and
                                                          not branches[child.id] for child in children):
            body = node.body + "\n" + "、".join(child.title for child in children)
            sources = unique(node.sources + [s for child in children for s in child.sources])
            if node.body and len(body) <= 3000 and len(sources) <= 24:
                node.body = body
                node.sources = sources
                for child in children:
                    merged[node.id].extend(merged[child.id])
                children = []
        if node is not root:
            # Prefer branches with substantive children over bare lists and repeated headings.
            children.sort(key=lambda child: (-sum(bool(item.body or item.latex) for item in branches[child.id]),
                                             not (child.body or child.latex)))
        branches[node.id] = children
        return node

    collapse(root)
    queue = deque([(root, iter(branches[root.id]))])
    count = included = 0
    while queue and count < limit - 1:
        parent, children = queue.popleft()
        child = next(children, None)
        if child is None or len(parent.children) >= 36:
            continue
        parent.children.append(child)
        count += 1
        included += len(merged[child.id])
        if branches[child.id]:
            queue.append((child, iter(branches[child.id])))
        queue.append((parent, children))
    return root, included


def compact(model: GeneratedNode, points: dict[str, ExtractedPoint], depth: int) -> GeneratedNode:
    """Merge redundant headings and remove unnecessary levels before tree validation."""
    def combine(left, right):
        ids = unique(left.point_ids + right.point_ids)
        evidence = [points[key] for key in ids]
        if len({point.sources[0].rsplit("-", 1)[0] for point in evidence}) > 1:
            return None
        if len({point.latex for point in evidence if point.latex}) > 1:
            return None
        if len({source for point in evidence for source in point.sources}) > 24:
            return None
        return GeneratedNode(title=left.title, kind="content" if ids else "group", point_ids=ids,
                             children=left.children + right.children)

    def visit(node, level):
        children = []
        pending = list(node.children)
        while pending:
            child = pending.pop(0)
            if title_key(node.title) == title_key(child.title):
                merged = combine(node.model_copy(update={"children": []}), child)
                if merged:
                    node = merged
                    pending[:0] = child.children
                    continue
            if child.kind == "group" and child.children and (len(child.children) == 1 or level + 1 >= depth):
                pending[:0] = child.children
                continue
            for index, sibling in enumerate(children):
                if title_key(sibling.title) == title_key(child.title):
                    merged = combine(sibling, child)
                    if merged:
                        children[index] = merged
                        break
            else:
                children.append(child)
        return node.model_copy(update={"children": [visit(child, level + 1) for child in children]})

    return visit(model, 1)


def materialize(model: GeneratedNode, points: dict[str, ExtractedPoint], mapping: dict[str, list[str]],
                existing: Node | None = None, *, is_root: bool = True, hydrate: bool = False) -> Node:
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
    children = [materialize(child, points, mapping, previous.pop(child.title, None), is_root=False, hydrate=hydrate)
                for child in model.children]
    if len(ids) == 1 and len(children) >= 2 and not model.latex:
        point = points[ids[0]]
        if (is_heading(point) and point.title == model.title and point.members
                and set(point.members) == {child.title for child in children}
                and all(child.kind == "group" or any(points[key].title == child.title
                        for key in mapping[child.id]) for child in children)):
            mapping[node_id] = []
            return Node(id=node_id, kind="group", title=model.title, children=children)
    body, latex = model.body, model.latex
    if hydrate and ids:
        formulas = unique(points[key].latex for key in ids if points[key].latex)
        latex = formulas[0] if len(formulas) == 1 else ""
        parts = []
        for key in ids:
            point = points[key]
            text = point.body
            if len(formulas) > 1 and point.latex:
                text = f"{text} {point.latex}".strip()
            if text and text not in parts:
                parts.append(text)
        body = "\n".join(parts)
        if len(body) > 3000:
            raise ModelOutputError("合并的知识点过多", feedback="Use fewer points per node, each with a short explanation.")
    return Node(id=node_id, kind=model.kind, title=model.title, body=body, latex=latex,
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
