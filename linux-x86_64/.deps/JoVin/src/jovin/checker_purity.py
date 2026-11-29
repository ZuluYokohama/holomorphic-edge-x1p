"""Closed syntax proof of input nonmutation for a bounded Python value domain.

This is neither a general Python analyzer nor an output-correctness proof. It
accepts one function over a plain list of at most eight plain int32 values.
All permitted operations are nonmutating builtins or syntax over those values;
no accepted result can expose an alias to the input list. No source is executed.
"""
from __future__ import annotations

import ast
import hashlib

VERSION = "renigma.operational-purity.v1"
OBLIGATION = "input_nonmutation_inside_candidate_process"


def validate_input(value):
    return (type(value) is list and len(value) <= 8
            and all(type(x) is int and -(2**31) <= x < 2**31 for x in value))


def _require(condition, reason="outside closed pure subset"):
    if not condition:
        raise ValueError(reason)


def _annotation(node):
    return (node is None or isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
            and node.value.id == "list" and isinstance(node.slice, ast.Name) and node.slice.id == "int")


def _expr(node, *, local=False):
    """Return a closed value type; names never resolve arbitrary Python objects."""
    if isinstance(node, ast.Constant):
        _require(type(node.value) in (int, bool) and -(2**31) <= node.value < 2**31)
        return "scalar"
    if isinstance(node, ast.Name):
        _require(local and node.id == "x")
        return "scalar"
    if isinstance(node, (ast.List, ast.Tuple)):
        _require(len(node.elts) <= 8 and all(_expr(x, local=local) == "scalar" for x in node.elts))
        return "list" if isinstance(node, ast.List) else "tuple"
    if isinstance(node, ast.UnaryOp):
        _require(isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)) and _expr(node.operand, local=local) == "scalar")
        return "scalar"
    if isinstance(node, ast.BinOp):
        _require(isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod)))
        _require(_expr(node.left, local=local) == _expr(node.right, local=local) == "scalar")
        return "scalar"
    if isinstance(node, ast.BoolOp):
        _require(isinstance(node.op, (ast.And, ast.Or)) and all(_expr(x, local=local) == "scalar" for x in node.values))
        return "scalar"
    if isinstance(node, ast.Compare):
        _require(all(isinstance(x, (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for x in node.ops))
        _require(all(_expr(x, local=local) == "scalar" for x in [node.left, *node.comparators]))
        return "scalar"
    if isinstance(node, ast.Subscript):
        _require(isinstance(node.value, ast.Name) and node.value.id == "xs")
        if isinstance(node.slice, ast.Slice):
            _require(all(x is None or _expr(x, local=local) == "scalar" for x in (node.slice.lower, node.slice.upper, node.slice.step)))
            return "list"  # A slice of a plain list is a fresh plain list.
        _require(_expr(node.slice, local=local) == "scalar")
        return "scalar"
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        _require(not local and len(node.generators) == 1, "nested/unbounded comprehensions forbidden")
        gen = node.generators[0]
        _require(not gen.is_async and isinstance(gen.target, ast.Name) and gen.target.id == "x"
                 and isinstance(gen.iter, ast.Name) and gen.iter.id == "xs")
        _require(all(_expr(x, local=True) == "scalar" for x in gen.ifs))
        _require(_expr(node.elt, local=True) == "scalar")
        return "list" if isinstance(node, ast.ListComp) else "generator"
    if isinstance(node, ast.Call):
        _require(isinstance(node.func, ast.Name))
        name = node.func.id
        _require(name in ("sorted", "min", "any", "all", "int"))
        if name == "sorted":
            _require(len(node.args) == 1 and len(node.keywords) <= 1)
            argument = node.args[0]
            _require(isinstance(argument, ast.Name) and argument.id == "xs"
                     or _expr(argument, local=local) in ("list", "tuple", "generator"))
            for keyword in node.keywords:
                _require(keyword.arg == "reverse" and isinstance(keyword.value, ast.Constant) and type(keyword.value.value) is bool)
            return "list"
        _require(not node.keywords)
        if name == "min":
            _require(len(node.args) == 2 and all(_expr(x, local=local) == "scalar" for x in node.args))
        elif name == "int":
            _require(len(node.args) == 1 and _expr(node.args[0], local=local) == "scalar")
        else:
            _require(len(node.args) == 1 and _expr(node.args[0], local=local) in ("list", "tuple", "generator"))
        return "scalar"
    raise ValueError("expression outside closed pure subset")


def _statement(node):
    if isinstance(node, ast.Return):
        _require(node.value is not None and _expr(node.value) == "list", "result must be a fresh list")
    elif isinstance(node, ast.If):
        _require(_expr(node.test) == "scalar")
        for child in [*node.body, *node.orelse]:
            _statement(child)
    elif isinstance(node, ast.Raise):
        call = node.exc
        _require(node.cause is None and isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                 and call.func.id == "OverflowError" and len(call.args) == 1 and not call.keywords)
        _require(isinstance(call.args[0], ast.Constant) and type(call.args[0].value) is str and len(call.args[0].value) <= 64)
    else:
        raise ValueError("statement outside closed pure subset")


def check_source(source):
    """Return bounded syntactic admission; execute only through qualified sandbox."""
    result = {"format": VERSION, "accepted": False, "obligation": OBLIGATION,
              "scope": "input nonmutation and no input-list alias exposure under plain list[int32], length<=8; not output correctness",
              "source_sha256": None}
    try:
        _require(type(source) is str and len(source.encode("utf-8")) <= 16384)
        result["source_sha256"] = hashlib.sha256(source.encode("utf-8")).hexdigest()
        tree = ast.parse(source)
        stack = [(tree, 0)]
        count = 0
        while stack:
            node, depth = stack.pop()
            count += 1
            _require(count <= 256 and depth <= 32, "AST size/depth limit")
            stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        body = list(tree.body)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and type(body[0].value.value) is str:
            body.pop(0)
        _require(len(body) == 1 and isinstance(body[0], ast.FunctionDef))
        fn = body[0]
        args = fn.args
        _require(fn.name == "f" and not fn.decorator_list and not fn.type_params and _annotation(fn.returns))
        _require(not args.posonlyargs and len(args.args) == 1 and args.args[0].arg == "xs"
                 and _annotation(args.args[0].annotation) and not args.kwonlyargs and not args.kw_defaults
                 and args.vararg is None and args.kwarg is None and not args.defaults)
        statements = list(fn.body)
        if statements and isinstance(statements[0], ast.Expr) and isinstance(statements[0].value, ast.Constant) and type(statements[0].value.value) is str:
            statements.pop(0)
        _require(bool(statements))
        for statement in statements:
            _statement(statement)
        result["accepted"] = True
    except (ValueError, SyntaxError, TypeError, UnicodeError, RecursionError) as exc:
        result["reason"] = str(exc)[:160]
    return result
