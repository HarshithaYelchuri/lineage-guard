"""Data classes shared by every layer. Nothing here imports from the rest of the package."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Clause(StrEnum):
    SELECT = "select"
    WHERE = "where"
    JOIN = "join"
    USING = "using"  # JOIN ... USING (name): the name must exist on both sides
    GROUP_BY = "group by"
    HAVING = "having"
    ORDER_BY = "order by"
    QUALIFY = "qualify"
    SET_OP = "set operation"  # a star whose column count must line up across UNION branches
    OTHER = "other"


class StarRole(StrEnum):
    NONE = "none"  # the output column comes from a written expression
    PLAIN = "plain"  # a star carried it; the output has the source column's name
    UNION_FIRST = "union_first"  # carried by a star in the branch that names the output
    UNION_OTHER = "union_other"  # carried by a star in a later branch; matched by position


class Confidence(StrEnum):
    CERTAIN = "certain"
    POSSIBLE = "possible"


@dataclass(frozen=True)
class Ref:
    """A column name written in a model's SQL, bound to the upstream column it reads."""

    model: str
    relation: str
    column: str
    clause: Clause
    line: int
    col: int
    start: int  # character offsets of the name in the model's SQL
    end: int
    bare: bool = False  # a lone column in a select list: fixing it as `new AS old` keeps the output name
    confidence: Confidence = Confidence.CERTAIN
    # SET_OP only: for each other branch, the columns its star puts at this position (empty if written out).
    # The set operation stays aligned after a drop only if every branch loses its column too.
    peers: tuple[tuple[tuple[str, str], ...], ...] = ()


@dataclass(frozen=True)
class Edge:
    """An upstream column feeds one of a model's output columns."""

    relation: str
    column: str
    model: str
    output: str
    star: StarRole = StarRole.NONE


@dataclass(frozen=True)
class Problem:
    """Something in a model that cannot build as written: a name that binds to nothing,
    or a set operation whose branches have different numbers of columns."""

    model: str
    name: str  # the written name; empty for a set operation
    line: int
    col: int
    start: int
    end: int
    reason: str
    clause: Clause = Clause.OTHER
    bare: bool = False  # as in Ref


@dataclass
class Relation:
    """A source table or a model. `columns` is None when they could not be worked out."""

    name: str
    columns: list[str] | None = None
    sql: str | None = None  # None for a source table
    path: str | None = None
    parents: list[str] = field(default_factory=list)
    refs: list[Ref] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    blind_stars: list[str] = field(default_factory=list)  # parents read through a star we could not expand
    unresolved: list[Problem] = field(default_factory=list)
    error: str | None = None  # set when the SQL could not be parsed; the model is then opaque

    @property
    def is_model(self) -> bool:
        return self.sql is not None

    @property
    def opaque(self) -> bool:
        return self.error is not None


@dataclass
class Project:
    relations: dict[str, Relation] = field(default_factory=dict)
    exposures: dict[str, list[str]] = field(default_factory=dict)  # report name -> relations it reads
    dialect: str = "duckdb"

    @property
    def models(self) -> list[Relation]:
        return [r for r in self.relations.values() if r.is_model]


@dataclass(frozen=True)
class Change:
    """Drop a column, or rename it when `new_name` is given."""

    relation: str
    column: str
    new_name: str | None = None

    @property
    def is_rename(self) -> bool:
        return self.new_name is not None


@dataclass(frozen=True)
class FixSite:
    """One place a developer must edit. `line` is 0 when the whole file needs a look."""

    model: str
    path: str | None
    line: int
    col: int
    clause: Clause
    confidence: Confidence
    reason: str
    suggestion: str | None = None  # text to put in place of sql[start:end + 1]
    start: int = 0
    end: int = 0


@dataclass
class ImpactReport:
    change: Change
    must_fix: list[FixSite] = field(default_factory=list)
    pass_through: list[tuple[str, str]] = field(default_factory=list)  # (model, column) a star carries on
    blocked: list[str] = field(default_factory=list)  # models downstream of a broken one
    exposures: list[str] = field(default_factory=list)  # reports at risk

    @property
    def broken(self) -> list[str]:
        """Models that certainly stop building."""
        return sorted({s.model for s in self.must_fix if s.confidence is Confidence.CERTAIN})

    @property
    def possibly_broken(self) -> list[str]:
        return sorted({s.model for s in self.must_fix} - set(self.broken))
