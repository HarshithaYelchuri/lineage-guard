"""Resolve one model: bind every written column name to the upstream column it reads.

sqlglot parses the SQL and attaches each column to a table alias. Everything after that is
ours: telling a written name from one a star carried, following names through CTEs and
subqueries back to real relations, and recording where each name sits in the file.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope
from sqlglot.schema import Schema

from .model import Clause, Confidence, Edge, Problem, Ref, StarRole

Col = tuple[str, str]  # (relation, column)

_WRITTEN = "lg_written"  # tag on select items the author wrote, so star expansions stand out
_CLAUSES = {
    "expressions": Clause.SELECT,
    "where": Clause.WHERE,
    "joins": Clause.JOIN,
    "group": Clause.GROUP_BY,
    "having": Clause.HAVING,
    "order": Clause.ORDER_BY,
    "qualify": Clause.QUALIFY,
}
_CARRIES_NAME = (StarRole.PLAIN, StarRole.UNION_FIRST)


class Catalog(Schema):
    """Columns of every relation known so far. None means the columns are unknown.

    Doubles as the schema sqlglot consults, so a model sees its parents' columns however
    it spells their names (`loans`, `main.loans`, `"db"."main"."loans"`).
    """

    def __init__(self, dialect: str = "duckdb") -> None:
        self._dialect = Dialect.get_or_raise(dialect)
        self.columns: dict[str, list[str] | None] = {}
        self._by_name: dict[str, list[str]] = {}

    def add(self, key: str, columns: list[str] | None) -> None:
        if key not in self.columns:
            self._by_name.setdefault(key.rsplit(".", 1)[-1], []).append(key)
        self.columns[key] = columns

    def key_of(self, table: exp.Table) -> str | None:
        if not table.name:
            return None  # a table function, not a relation
        written = ".".join(p.lower() for p in (table.catalog, table.db, table.name) if p)
        matches = [
            k
            for k in self._by_name.get(table.name.lower(), [])
            if k == written or k.endswith("." + written) or written.endswith("." + k)
        ]
        if len(matches) == 1:
            return matches[0]
        return written if written in matches else None

    # --- sqlglot Schema interface ---

    @property
    def dialect(self) -> Dialect:
        return self._dialect

    @property
    def supported_table_args(self) -> tuple[str, ...]:
        return ("this", "db", "catalog")

    @property
    def empty(self) -> bool:
        return not self.columns

    def add_table(self, *args, **kwargs) -> None:
        raise NotImplementedError("use Catalog.add")

    def column_names(self, table, only_visible=False, dialect=None, normalize=None) -> list[str]:
        key = self.key_of(table) if isinstance(table, exp.Table) else str(table).lower()
        return list(self.columns.get(key) or []) if key else []

    def get_column_type(self, table, column, dialect=None, normalize=None) -> exp.DataType:
        return exp.DataType.build("unknown")


@dataclass
class Resolution:
    columns: list[str] | None
    refs: list[Ref]
    edges: list[Edge]
    parents: list[str]
    blind_stars: list[str]
    unresolved: list[Problem]


@dataclass
class _Written:
    name: str
    qualifier: str
    start: int
    end: int
    clause: Clause
    bare: bool
    select: int  # id() of the enclosing Select
    in_star: bool = False  # named in `* EXCLUDE (..)` or `* REPLACE (.. AS name)`: the star must carry it


@dataclass
class _Out:
    """One output column of a scope, with where it came from."""

    name: str
    feeds: frozenset[Col] = frozenset()
    carried: dict[Col, StarRole] = field(default_factory=dict)  # upstream columns a star carried here unchanged
    certain: bool = True
    star_at: int = -1  # offset of the star that carried it
    branches: list[tuple[int, tuple[Col, ...]]] | None = None  # set operations: (star offset, columns) per branch


_NOT_A_RELATION = object()
_MAY_NAME_AN_ALIAS = (Clause.HAVING, Clause.QUALIFY, Clause.ORDER_BY)


def resolve(model: str, sql: str, catalog: Catalog) -> Resolution:
    """Raises sqlglot.errors.SqlglotError if the SQL cannot be parsed."""
    tree = sqlglot.parse_one(sql, dialect=catalog.dialect)
    written, slots = _note_what_was_written(tree)
    qualify(
        tree,
        dialect=catalog.dialect,
        schema=catalog,
        allow_partial_qualification=True,  # a name that binds to nothing is a finding, not a crash
        validate_qualify_columns=False,
        quote_identifiers=False,
        identify=False,
    )
    return _Walk(model, sql, catalog, written, slots).run(build_scope(tree))


def _star_of(item: exp.Expression) -> exp.Star | None:
    if isinstance(item, exp.Star):
        return item
    if isinstance(item, exp.Column) and isinstance(item.this, exp.Star):
        return item.this
    return None


def _note_what_was_written(tree: exp.Expression):
    """Before sqlglot rewrites the tree, record every written column name and every star."""
    slots: dict[int, list[tuple[str, int] | None]] = {}
    for select in tree.find_all(exp.Select):
        row: list[tuple[str, int] | None] = []
        for item in select.expressions:
            star = _star_of(item)
            if star is None:
                item.meta[_WRITTEN] = True
                row.append(None)
            else:
                qualifier = item.table.lower() if isinstance(item, exp.Column) else ""
                row.append((qualifier, star.meta.get("start", -1)))
        slots[id(select)] = row

    written: dict[int, _Written] = {}

    def note(ident: exp.Expression, qualifier: str, select, clause: Clause, bare: bool, in_star: bool = False) -> None:
        if isinstance(ident, exp.Identifier) and "start" in ident.meta:
            start = ident.meta["start"]
            written[start] = _Written(ident.name.lower(), qualifier, start, ident.meta["end"], clause, bare, id(select), in_star)

    for col in tree.find_all(exp.Column):
        select, clause = _clause_of(col)
        if isinstance(col.parent, exp.Star):  # * EXCLUDE (name)
            note(col.this, _star_qualifier(col.parent), select, clause, False, in_star=True)
        else:
            note(col.this, col.table.lower(), select, clause, col.parent is select and col.arg_key == "expressions")
    for star in tree.find_all(exp.Star):  # * REPLACE (expression AS name)
        for item in star.args.get("replace") or []:
            if isinstance(item, exp.Alias):
                note(item.args["alias"], _star_qualifier(star), star.find_ancestor(exp.Select), Clause.SELECT, False, in_star=True)
    for join in tree.find_all(exp.Join):  # USING (id) names a column on both sides
        for ident in join.args.get("using") or []:
            note(ident, "", join.find_ancestor(exp.Select), Clause.USING, False)
    return written, slots


def _star_qualifier(star: exp.Star) -> str:
    return star.parent.table.lower() if isinstance(star.parent, exp.Column) else ""


def _clause_of(node: exp.Expression) -> tuple[exp.Select | None, Clause]:
    while node.parent is not None:
        if isinstance(node.parent, exp.Select):
            return node.parent, _CLAUSES.get(node.arg_key, Clause.OTHER)
        node = node.parent
    return None, Clause.OTHER


class _Walk:
    def __init__(self, model: str, sql: str, catalog: Catalog, written: dict[int, _Written], slots) -> None:
        self.model, self.sql, self.catalog = model, sql, catalog
        self.written, self.slots = written, slots
        self.outs: dict[int, list[_Out] | None] = {}  # per scope; None when a star could not be expanded
        self.blind: dict[int, set[str]] = {}  # per scope: relations behind such a star
        self.refs: dict[tuple[int, str, str], Ref] = {}
        self.bound: set[int] = set()
        self.parents: list[str] = []
        self.unresolved: list[Problem] = []

    def run(self, root: Scope | None) -> Resolution:
        if root is None:
            return Resolution(None, [], [], [], [], [])
        scopes = list(root.traverse())  # children before parents
        for scope in scopes:
            for source in scope.sources.values():
                if isinstance(source, exp.Table):
                    self._relation(source)
            self.outs[id(scope)] = self._outputs(scope)
            self._bind(scope)
        self._bind_names_sqlglot_left_alone({id(s.expression): s for s in scopes})

        outs = self.outs[id(root)]
        columns: list[str] | None = None
        edges: dict[tuple[str, str, str], Edge] = {}
        if outs is not None:
            columns = list(dict.fromkeys(o.name for o in outs))
            for out in outs:
                for rel, col in sorted(out.feeds):
                    edges.setdefault(
                        (rel, col, out.name),
                        Edge(rel, col, self.model, out.name, out.carried.get((rel, col), StarRole.NONE)),
                    )
        return Resolution(
            columns,
            sorted(self.refs.values(), key=lambda r: (r.start, r.relation, r.column)),
            list(edges.values()),
            self.parents,
            sorted(self.blind.get(id(root), ())),
            self.unresolved,
        )

    # --- where a name comes from ---

    def _relation(self, table: exp.Table) -> str | None:
        key = self.catalog.key_of(table)
        if key is None:
            if not table.name:
                return None
            key = ".".join(p.lower() for p in (table.catalog, table.db, table.name) if p)
            self.catalog.add(key, None)  # a table nobody declared: columns unknown
        if key not in self.parents:
            self.parents.append(key)
        return key

    def _lookup(self, scope: Scope, alias: str, name: str):
        """The output `alias.name` as seen from `scope`: an _Out, None if the source has no
        such column, or _NOT_A_RELATION for sources that are not tables or queries."""
        source = None
        at: Scope | None = scope
        while at is not None and source is None:  # a correlated subquery reads its parent's sources
            source = at.sources.get(alias) or at.sources.get(alias.lower())
            at = at.parent
        if isinstance(source, exp.Table):
            key = self._relation(source)
            if key is None:
                return _NOT_A_RELATION
            columns = self.catalog.columns.get(key)
            if columns is not None and name not in columns:
                return None
            return _Out(name, frozenset({(key, name)}), {(key, name): StarRole.PLAIN}, certain=columns is not None)
        if isinstance(source, Scope):
            if id(source) not in self.outs:
                return _NOT_A_RELATION
            outs = self.outs[id(source)]
            if outs is None:  # the name may be coming through a star we could not expand
                behind = {(rel, name) for rel in self.blind.get(id(source), ())}
                return _Out(name, frozenset(behind), dict.fromkeys(behind, StarRole.PLAIN), certain=False)
            return next((o for o in outs if o.name == name), None)
        return _NOT_A_RELATION

    # --- what a scope outputs ---

    def _outputs(self, scope: Scope) -> list[_Out] | None:
        expr = scope.expression
        if isinstance(expr, exp.SetOperation):
            return self._set_operation(scope, expr)
        if not isinstance(expr, exp.Select):
            self.blind[id(scope)] = set()
            return None
        own = {id(c) for c in scope.columns}
        outs: list[_Out] = []
        for item, star_at in zip(expr.expressions, self._star_per_item(expr)):
            if _star_of(item) is not None:  # sqlglot could not expand it: a source's columns are unknown
                self.blind[id(scope)] = self._behind_star(scope, item)
                return None
            inner, name = item.unalias(), item.alias_or_name.lower()
            if star_at is not None and isinstance(inner, exp.Column) and inner.name.lower() == name:
                found = self._lookup(scope, inner.table, name)
                if isinstance(found, _Out):
                    outs.append(_Out(name, found.feeds, dict(found.carried), found.certain, star_at))
                    continue
            feeds: set[Col] = set()
            for col in inner.find_all(exp.Column):
                if id(col) in own and isinstance(found := self._lookup(scope, col.table, col.name.lower()), _Out):
                    feeds |= found.feeds
            outs.append(_Out(name, frozenset(feeds)))
        return outs

    def _star_per_item(self, select: exp.Select) -> list[int | None]:
        """For each select item after expansion: the offset of the star that produced it, or None."""
        slots = self.slots.get(id(select), [])
        result: list[int | None] = []
        i = 0
        for item in select.expressions:
            if _WRITTEN in item.meta or _WRITTEN in item.unalias().meta:
                while i < len(slots) and slots[i] is not None:
                    i += 1
                i += 1
                result.append(None)
                continue
            inner = item.unalias()
            table = inner.table.lower() if isinstance(inner, exp.Column) else ""
            j = i
            while j < len(slots) and slots[j] is not None and slots[j][0] not in ("", table):
                j += 1
            if j < len(slots) and slots[j] is not None:
                result.append(slots[j][1])
                i = j
            else:
                result.append(None)  # generated by sqlglot, for example COALESCE for a USING column
        return result

    def _behind_star(self, scope: Scope, star_item: exp.Expression) -> set[str]:
        qualifier = star_item.table if isinstance(star_item, exp.Column) else ""
        behind: set[str] = set()
        for alias, source in scope.sources.items():
            if qualifier and alias != qualifier:
                continue
            if isinstance(source, exp.Table):
                if key := self._relation(source):
                    behind.add(key)
            elif isinstance(source, Scope):
                behind |= self.blind.get(id(source), set())
        return behind

    def _set_operation(self, scope: Scope, expr: exp.SetOperation) -> list[_Out] | None:
        if len(scope.set_operation_scopes) != 2:
            self.blind[id(scope)] = set()
            return None
        left, right = (self.outs.get(id(s)) for s in scope.set_operation_scopes)
        if left is None or right is None:
            self.blind[id(scope)] = set().union(*(self.blind.get(id(s), set()) for s in scope.set_operation_scopes))
            return None
        by_name = bool(expr.args.get("by_name"))
        if not by_name and len(left) != len(right):
            at = min((o.star_at for o in (*left, *right) if o.star_at >= 0), default=0)
            line, column = self._position(at)
            reason = f"set operation branches have {len(left)} and {len(right)} columns"
            self.unresolved.append(Problem(self.model, "", line, column, at, at, reason, Clause.SET_OP))
            self.blind[id(scope)] = set()
            return None  # what it emits is anyone's guess until it is fixed, so its readers are not judged
        outs: list[_Out] = []
        for i, first in enumerate(left):
            other = next((o for o in right if o.name == first.name), None) if by_name else (right[i] if i < len(right) else None)
            carried = dict(first.carried)
            feeds, certain = first.feeds, first.certain
            if other is not None:
                feeds, certain = feeds | other.feeds, certain and other.certain
                for col, role in other.carried.items():
                    carried.setdefault(col, role)
            branches = None
            if not by_name:  # branches line up by position, and the first one names the output
                carried = {
                    col: StarRole.UNION_FIRST if col in first.carried and role in _CARRIES_NAME else StarRole.UNION_OTHER
                    for col, role in carried.items()
                }
                branches = [b for side in (first, other) if side is not None for b in self._branches(side)]
                for k, (star_at, columns) in enumerate(branches):
                    peers = tuple(cols for j, (_, cols) in enumerate(branches) if j != k)
                    for rel, col in columns:
                        self._add_ref(star_at, star_at, rel, col, Clause.SET_OP, False, certain, peers)
            outs.append(_Out(first.name, feeds, carried, certain, first.star_at, branches))
        return outs

    @staticmethod
    def _branches(out: _Out) -> list[tuple[int, tuple[Col, ...]]]:
        if out.branches is not None:
            return out.branches  # a nested set operation: its branches join ours
        return [(out.star_at, tuple(sorted(out.carried)) if out.star_at >= 0 else ())]

    # --- refs ---

    def _bind(self, scope: Scope) -> None:
        for col in scope.columns:
            ident = col.this
            start = ident.meta.get("start") if isinstance(ident, exp.Identifier) else None
            w = self.written.get(start)
            if w is None or start in self.bound:
                continue
            self.bound.add(start)
            if col.table:
                found = self._lookup(scope, col.table, w.name)
                if found is None:
                    self._problem(w, f"{col.table}.{w.name} does not exist")
                elif isinstance(found, _Out):
                    self._refs_for(w, found)
                continue
            # sqlglot could not attach it to a table: only sources with unknown columns can own it
            guesses = [f for alias in scope.sources if isinstance(f := self._lookup(scope, alias, w.name), _Out)]
            guesses = [f for f in guesses if not f.certain]
            if not guesses:
                self._problem(w, f"{w.name} is not a column of any table read here")
            for found in guesses:
                self._refs_for(w, found)

    def _bind_names_sqlglot_left_alone(self, scope_of: dict[int, Scope]) -> None:
        """Bind by name what the pass above never saw: USING columns and `* EXCLUDE (x)` names, which
        are gone from the tree after qualify, and bare names in HAVING, QUALIFY and ORDER BY, which
        sqlglot skips because they may be select aliases."""
        for w in self.written.values():
            scope = scope_of.get(w.select)
            if w.start in self.bound or scope is None:
                continue
            found = [self._lookup(scope, alias, w.name) for alias in ([w.qualifier] if w.qualifier else scope.sources)]
            for out in found:
                if isinstance(out, _Out):
                    self._refs_for(w, out)
            if any(out is not None for out in found):
                continue
            if w.in_star:
                self._problem(w, f"{w.name} is not a column of the star it is listed under")
            elif w.clause in _MAY_NAME_AN_ALIAS and not self._alias_or_outer_column(scope, w.name):
                self._problem(w, f"{w.name} is not a column of any table read here")

    def _alias_or_outer_column(self, scope: Scope, name: str) -> bool:
        if name in (n.lower() for n in scope.expression.named_selects):
            return True
        at = scope.parent
        while at is not None:  # a correlated subquery may be reading the query around it
            if any(self._lookup(at, alias, name) is not None for alias in at.sources):
                return True
            at = at.parent
        return False

    def _refs_for(self, w: _Written, found: _Out) -> None:
        for (rel, col), role in found.carried.items():
            if role in _CARRIES_NAME:
                self._add_ref(w.start, w.end, rel, col, w.clause, w.bare, found.certain)

    def _position(self, start: int) -> tuple[int, int]:
        return self.sql.count("\n", 0, start) + 1, start - (self.sql.rfind("\n", 0, start) + 1) + 1

    def _problem(self, w: _Written, reason: str) -> None:
        line, column = self._position(w.start)
        self.unresolved.append(Problem(self.model, w.name, line, column, w.start, w.end, reason, w.clause, w.bare))

    def _add_ref(self, start, end, rel, col, clause: Clause, bare: bool, certain: bool, peers=()) -> None:
        line, column = self._position(start)
        confidence = Confidence.CERTAIN if certain else Confidence.POSSIBLE
        ref = Ref(self.model, rel, col, clause, line, column, start, end, bare, confidence, peers)
        if clause is Clause.SET_OP:
            self.refs[start, rel, col] = ref  # an enclosing set operation sees more branches: latest wins
        else:
            self.refs.setdefault((start, rel, col), ref)
