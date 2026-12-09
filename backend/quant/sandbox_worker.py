"""Isolated JSON worker for the restricted Python signal language."""

import ast
import builtins
import json
import math
import os
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace


SIGNAL = "generate_target_weights"
ARGUMENTS = ("history_df", "current_positions", "params")
BUILTINS = {
    name: getattr(builtins, name) for name in (
        "abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len",
        "list", "max", "min", "range", "reversed", "round", "set", "sorted", "str",
        "sum", "tuple", "zip",
    )
}
EXPORTS = {
    "math": frozenset((
        "ceil", "cos", "exp", "fabs", "floor", "inf", "isfinite", "isnan", "log", "log10", "nan", "pi", "sin", "sqrt",
    )),
    "numpy": frozenset((
        "abs", "array", "clip", "diff", "inf", "isfinite", "isnan", "log", "log1p",
        "max", "maximum", "mean", "median", "min", "minimum", "nan", "nanmean",
        "ones", "percentile", "sign", "sqrt", "std", "sum", "where", "zeros",
    )),
    "pandas": frozenset(("DataFrame", "Series", "concat", "isna", "notna", "to_datetime", "to_numeric")),
    "quant_factors": frozenset(("compute_factors",)),
}
ATTRIBUTES = frozenset((
    "at", "columns", "empty", "iat", "iloc", "index", "loc", "shape", "values",
))
METHODS = frozenset((
    "abs", "all", "any", "append", "assign", "astype", "clip", "copy", "count",
    "cumprod", "cumsum", "diff", "drop", "dropna", "ewm", "extend", "ffill", "fillna",
    "get", "groupby", "head", "isna", "isin", "items", "keys", "max",
    "mean", "median", "merge", "min", "notna", "pct_change", "quantile", "rank", "reset_index",
    "rolling", "round", "shift", "sort_index", "sort_values", "std", "sum", "tail",
    "to_dict", "to_list", "to_numpy", "tolist", "unique", "values", "var",
))
ATTRIBUTES |= METHODS | frozenset().union(*EXPORTS.values())
NODES = (
    ast.Module, ast.FunctionDef, ast.Lambda, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.AugAssign,
    ast.AnnAssign, ast.Expr, ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Pass,
    ast.Import, ast.ImportFrom, ast.alias, ast.Name, ast.Load, ast.Store, ast.Constant,
    ast.Attribute, ast.Subscript, ast.Slice, ast.Call, ast.keyword, ast.IfExp, ast.Dict,
    ast.List, ast.Tuple, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp,
    ast.comprehension, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.And, ast.Or,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.BitAnd,
    ast.BitOr, ast.BitXor, ast.Invert, ast.UAdd, ast.USub, ast.Not, ast.Eq, ast.NotEq,
    ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)
ANNOTATIONS = (ast.Name, ast.Load, ast.Subscript, ast.Tuple)
ANNOTATION_NAMES = {"dict", "str", "float", "int", "list", "bool"}


def validate(code):
    if len(code) > 32_768:
        raise ValueError("Signal code exceeds the size limit")
    tree = ast.parse(code)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    if any(not isinstance(node, (ast.FunctionDef, ast.Import, ast.ImportFrom)) for node in tree.body):
        raise ValueError("Only imports and function definitions are permitted at module scope")
    entry = [node for node in functions if node.name == SIGNAL]
    if len(entry) != 1 or tuple(arg.arg for arg in entry[0].args.args) != ARGUMENTS:
        raise ValueError("Expected generate_target_weights(history_df, current_positions, params)")
    for node in ast.walk(tree):
        if not isinstance(node, NODES):
            raise ValueError(f"Signal syntax is not permitted: {type(node).__name__}")
        if isinstance(node, ast.FunctionDef) and (node.name.startswith("_") or node.decorator_list):
            raise ValueError("Decorators, private names and extended function signatures are not permitted")
        if isinstance(node, ast.arguments) and (
            node.defaults or node.posonlyargs or node.kwonlyargs or node.vararg or node.kwarg
        ):
            raise ValueError("Decorators, private names and extended function signatures are not permitted")
        if isinstance(node, (ast.arg, ast.Name)):
            name = node.arg if isinstance(node, ast.arg) else node.id
            if name.startswith("_") or name in {"open", "eval", "exec", "os", "sys", "socket", "subprocess"}:
                raise ValueError(f"Signal name is not permitted: {name}")
        if isinstance(node, ast.Attribute) and (node.attr not in ATTRIBUTES or not isinstance(node.ctx, ast.Load)):
            raise ValueError(f"Signal attribute is not permitted: {node.attr}")
        if isinstance(node, ast.Import) and any(alias.name not in EXPORTS for alias in node.names):
            raise ValueError("Only math, numpy, pandas and quant_factors imports are permitted")
        if isinstance(node, ast.ImportFrom) and (
            node.level or node.module not in EXPORTS
            or any(alias.name not in EXPORTS[node.module] for alias in node.names)
        ):
            raise ValueError("Import is outside the permitted numeric API")
        if isinstance(node, ast.alias) and node.asname and node.asname.startswith("_"):
            raise ValueError("Private import aliases are not permitted")
        if isinstance(node, ast.keyword) and (node.arg is None or node.arg.startswith("_")):
            raise ValueError("Expanded or private keyword arguments are not permitted")
        annotation = None
        if isinstance(node, (ast.arg, ast.AnnAssign)):
            annotation = node.annotation
        elif isinstance(node, ast.FunctionDef):
            annotation = node.returns
        if annotation and any(
            not isinstance(part, ANNOTATIONS)
            or (isinstance(part, ast.Name) and part.id not in ANNOTATION_NAMES)
            for part in ast.walk(annotation)
        ):
            raise ValueError("Only basic type annotations are permitted")
    return compile(tree, "<signal>", "exec")


def limit_memory():
    limit = 768 * 1024 * 1024
    if os.name != "nt":
        import resource

        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        return

    import ctypes as c
    from ctypes import wintypes as w

    class BasicLimits(c.Structure):
        _fields_ = [
            ("process_time", c.c_longlong), ("job_time", c.c_longlong), ("flags", w.DWORD),
            ("min_working_set", c.c_size_t), ("max_working_set", c.c_size_t),
            ("active_limit", w.DWORD), ("affinity", c.c_size_t), ("priority", w.DWORD),
            ("scheduling", w.DWORD),
        ]

    class ExtendedLimits(c.Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io_counters", c.c_ulonglong * 6),
            ("process_memory", c.c_size_t), ("job_memory", c.c_size_t),
            ("peak_process_memory", c.c_size_t), ("peak_job_memory", c.c_size_t),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (c.c_void_p, w.LPCWSTR)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    job = kernel.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.process_memory = limit
    # The handle belongs to this worker and is released when it exits.
    if not (job and kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise c.WinError(c.get_last_error())


def run():
    limit_memory()
    import numpy as np
    import pandas as pd

    modules = {"math": math, "numpy": np, "pandas": pd}
    restricted = {
        name: SimpleNamespace(**{key: getattr(module, key) for key in EXPORTS[name]})
        for name, module in modules.items()
    }
    # Isolated Python omits the script directory from sys.path. Load only the
    # trusted sibling file, without widening module resolution for strategies.
    factors = runpy.run_path(str(Path(__file__).with_name("factors.py")))

    class FactorModule:
        __slots__ = ()
        compute_factors = staticmethod(factors["compute_factors"])

    restricted["quant_factors"] = FactorModule()

    def import_numeric(name, globals=None, locals=None, fromlist=(), level=0):
        return restricted[name]

    safe_builtins = {**BUILTINS, "__import__": import_numeric}
    compiled = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if compiled is None:
                compiled = validate(request["code"])
                result = {}
            else:
                scope = {"__builtins__": safe_builtins}
                exec(compiled, scope)
                history = pd.DataFrame(request["history"])
                weights = scope[SIGNAL](history, request["positions"], request["params"])
                if type(weights) is not dict or any(
                    type(symbol) is not str or isinstance(value, (bool, np.bool_))
                    or not isinstance(value, (int, float, np.integer, np.floating))
                    for symbol, value in weights.items()
                ):
                    raise ValueError("Signal must return a dictionary of symbols and numeric weights")
                result = {"weights": {symbol: str(value) for symbol, value in weights.items()}}
        except Exception as exc:
            result = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    run()
