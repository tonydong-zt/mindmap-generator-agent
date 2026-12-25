from collections.abc import Iterator
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Language = Literal["zh", "en"]
Detail = Literal["concise", "standard", "detailed"]
Mode = Literal["independent", "merged"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
DETAIL_LIMITS: dict[Detail, tuple[int, int]] = {
    "concise": (4, 36),
    "standard": (5, 90),
    "detailed": (6, 160),
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Preferences(Contract):
    language: Language = "zh"
    detail: Detail = "standard"
    mode: Mode = "independent"


class NodeFields(Contract):
    kind: Literal["content", "group"] = "content"
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=3000)
    latex: str = Field(default="", max_length=500)

    def check_fields(self, refs: list[str], *, required: bool = True) -> Self:
        if self.kind == "group" and (self.body or self.latex or refs):
            raise ValueError("结构节点只能包含标题和子节点")
        if self.kind == "content" and required and not refs:
            raise ValueError("知识节点必须关联来源或知识点 ID")
        return self


class Node(NodeFields):
    id: Identifier
    sources: list[Identifier] = Field(default_factory=list, max_length=24)
    children: list["Node"] = Field(default_factory=list, max_length=36)

    @model_validator(mode="after")
    def check_node(self) -> Self:
        return self.check_fields(self.sources, required=False)


def walk(root: Node, depth: int = 1) -> Iterator[tuple[Node, int]]:
    yield root, depth
    for child in root.children:
        yield from walk(child, depth + 1)


class TreeSizeError(ValueError):
    pass


def validate_tree(root: Node, allowed: set[str], detail: Detail = "detailed") -> None:
    max_depth, max_count = DETAIL_LIMITS[detail]
    seen: set[str] = set()
    deepest = 0
    for node, depth in walk(root):
        deepest = max(deepest, depth)
        if node.id in seen:
            raise ValueError("发现重复的节点 ID")
        if node.kind == "group" and not node.children:
            raise ValueError("结构节点至少需要一个子节点")
        if not set(node.sources) <= allowed:
            raise ValueError("发现不属于该导图的课件引用")
        seen.add(node.id)
    if deepest > max_depth or len(seen) > max_count:
        raise TreeSizeError(
            f"导图有 {deepest} 层、{len(seen)} 个节点，当前上限为 {max_depth} 层、{max_count} 个节点"
        )


class Position(Contract):
    x: float = Field(ge=-100_000, le=100_000, allow_inf_nan=False)
    y: float = Field(ge=-100_000, le=100_000, allow_inf_nan=False)


class MapContent(Contract):
    root: Node
    positions: dict[Identifier, Position] = Field(default_factory=dict, max_length=160)
    collapsed: list[Identifier] = Field(default_factory=list, max_length=160)

    @model_validator(mode="after")
    def validate_view(self) -> Self:
        ids = {node.id for node, _ in walk(self.root)}
        if not self.positions.keys() <= ids or not set(self.collapsed) <= ids:
            raise ValueError("画布状态包含不存在的节点")
        return self


class SaveMap(MapContent):
    revision: int = Field(ge=1)


class RestoreMap(Contract):
    revision: int = Field(ge=1)


class AiEdit(Contract):
    revision: int = Field(ge=1)
    node_id: Identifier
    instruction: str = Field(min_length=1, max_length=800)


class ChatMessage(Contract):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=4000)


class ChatRequest(Contract):
    question: str = Field(min_length=1, max_length=2000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=8)
    map_id: str | None = Field(default=None, max_length=64)
    node_id: str | None = Field(default=None, max_length=64)


class ChatAnswer(Contract):
    answer: str = Field(min_length=1, max_length=12000)


class Point(Contract):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=900)
    latex: str = Field(default="", max_length=500)
    sources: list[Identifier] = Field(min_length=1, max_length=16)


class Relation(Contract):
    relation: str = Field(min_length=1, max_length=120)
    target: str = Field(min_length=1, max_length=120)


Concept = Annotated[str, StringConstraints(min_length=1, max_length=120)]


class ExtractedPoint(Point):
    path: list[Concept] = Field(default_factory=list, max_length=8)
    members: list[Concept] = Field(default_factory=list, max_length=36)
    links: list[Relation] = Field(default_factory=list, max_length=12)


class Extraction(Contract):
    points: list[ExtractedPoint] = Field(max_length=28)


class ModelNode(NodeFields):
    sources: list[Identifier] = Field(default_factory=list, max_length=16)
    children: list["ModelNode"] = Field(default_factory=list, max_length=36)

    @model_validator(mode="after")
    def check_node(self) -> Self:
        return self.check_fields(self.sources)


class ModelTree(Contract):
    root: ModelNode


class GeneratedNode(NodeFields):
    point_ids: list[Identifier] = Field(default_factory=list, max_length=160)
    children: list["GeneratedNode"] = Field(default_factory=list, max_length=36)

    @model_validator(mode="after")
    def check_node(self) -> Self:
        return self.check_fields(self.point_ids)


class GeneratedTree(Contract):
    root: GeneratedNode


class CheckIssue(Contract):
    node_id: Identifier
    kind: Literal["missing", "duplicate", "unsupported", "hierarchy", "relation", "insufficient_evidence"]
    point_ids: list[Identifier] = Field(default_factory=list, max_length=160)
    message: str = Field(min_length=1, max_length=240)
    sources: list[Identifier] = Field(default_factory=list, max_length=12)


class Review(Contract):
    issues: list[CheckIssue] = Field(max_length=24)


class Patch(Contract):
    branch: int = Field(ge=1, le=12)
    replacement: GeneratedNode | None


class Repairs(Contract):
    patches: list[Patch] = Field(max_length=12)

