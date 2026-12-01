import itertools
from collections import Counter
from collections.abc import Iterable, Iterator

import lark

from larql.exceptions import BlankNodeLabelScopeError

type BlankNodeLabelScope = list[lark.Token]
"""The BLANK_NODE_LABEL tokens of a label scope in document order."""


class BlankNodeLabelScopeValidator(lark.Visitor):
    """Validator for blank node labels reused across label scopes.

    See SPARQL 1.2 Query Language, 19.6 Blank Nodes and Blank Node Identifiers:

        The same blank node identifier cannot be used in:
        - two separate basic graph patterns in a SPARQL Query
        - two WHERE clauses within a single SPARQL update request
        - two INSERT DATA operations within a single SPARQL update request

    A basic graph pattern is a sequence of triples blocks in a group, where FILTERs
    don't end the basic graph pattern but every other graph pattern does,
    see SPARQL 1.2 Query Language, 5.1 and 10.1:

        A sequence of triple patterns, with optional filters, comprises a single
        basic graph pattern. Any other graph pattern terminates a basic graph pattern.

        Use of BIND ends the preceding basic graph pattern.

    So BGPs are split along the direct children of [56] GroupGraphPatternSub,
    at every [60] GraphPatternNotTriples except [74] Filter.
    Property paths don't end a basic graph pattern.

    Basic graph patterns of all WHERE clauses in an update request are checked together,
    which covers both two basic graph patterns in a WHERE clause and two WHERE clauses.
    INSERT DATA operations are checked separately, each one being a single label scope.
    Labels may be reused across templates and between template and WHERE clause.

    Note that a reused label is reported at its first occurrence in traversal order:
    outer groups are traversed before their nested groups,
    so this is not necessarily the first occurrence in the query string.
    """

    def query_unit(self, tree: lark.Tree) -> None:
        _check_blank_node_label_scope(tree=tree)

    def update_unit(self, tree: lark.Tree) -> None:
        _check_blank_node_label_scope(tree=tree)


def _check_blank_node_label_scope(tree: lark.Tree) -> None:
    reused_labels: Iterator[lark.Token] = itertools.chain(
        _get_reused_labels(scopes=_get_basic_graph_pattern_scopes(tree=tree)),
        _get_reused_labels(scopes=_get_insert_data_scopes(tree=tree)),
    )

    match next(reused_labels, None):
        case None:
            return
        case lark.Token(line=int() as line, column=int() as column) as label:
            raise BlankNodeLabelScopeError(line=line, column=column, label=label)
        case _:  # pragma: no cover
            assert False, "This should never happen."


def _get_reused_labels(scopes: Iterable[BlankNodeLabelScope]) -> Iterator[lark.Token]:
    # each scope counts a label once, so a count > 1 means several scopes;
    # dict.fromkeys deduplicates in document order, Counter keeps the first token
    counts: Counter[lark.Token] = Counter(
        itertools.chain.from_iterable(map(dict.fromkeys, scopes))
    )
    return (label for label, count in counts.items() if count > 1)


def _get_basic_graph_pattern_scopes(tree: lark.Tree) -> Iterator[BlankNodeLabelScope]:
    for group in _find_topdown(tree=tree, data="group_graph_pattern_sub"):
        # compute lazily to not exhaust the itertools.groupby stream early
        basic_graph_patterns: Iterator[Iterator[lark.Tree | lark.Token]] = (
            children
            for is_delimiter, children in itertools.groupby(
                group.children, key=_is_basic_graph_pattern_delimiter
            )
            if not is_delimiter
        )

        for bgp in basic_graph_patterns:
            yield [
                bnode_label
                for child in bgp
                if isinstance(child, lark.Tree) and child.data == "triples_block"
                for bnode_label in _get_bnode_labels(tree=child)
            ]


def _get_insert_data_scopes(tree: lark.Tree) -> Iterator[BlankNodeLabelScope]:
    for insert_data in _find_topdown(tree=tree, data="insert_data"):
        yield list(_get_bnode_labels(tree=insert_data))


def _is_basic_graph_pattern_delimiter(child: lark.Tree | lark.Token) -> bool:
    # GroupGraphPatternSub ::= TriplesBlock? ( GraphPatternNotTriples '.'? TriplesBlock? )*
    match child:
        case lark.Tree(
            data="graph_pattern_not_triples", children=[lark.Tree(data="filter")]
        ):
            return False
        case lark.Tree(data="graph_pattern_not_triples"):
            return True
        case _:  # triples_block or '.'
            return False


def _get_bnode_labels(tree: lark.Tree) -> Iterator[lark.Token]:
    # not tree.scan_values: it recurses, and triples_block nests once per triple;
    # BLANK_NODE_LABEL is the only child of blank_node, so this is document order
    return (
        child
        for subtree in tree.iter_subtrees_topdown()
        for child in subtree.children
        if isinstance(child, lark.Token) and child.type == "BLANK_NODE_LABEL"
    )


def _find_topdown(tree: lark.Tree, data: str) -> Iterator[lark.Tree]:
    return filter(lambda subtree: subtree.data == data, tree.iter_subtrees_topdown())
